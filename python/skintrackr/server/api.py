"""Authenticated activity API: GPX export, archiving, bulk imports, Strava exports, vert stats, the map's activities
and tracks, the logbook (and uploading tracks for its activities without one), and CalTopo exports of an area's
tracks.

Activities matched in the athlete's Strava export show Strava's names and ids (`apply_matches`); the index itself
keeps intervals.icu's, which the sync compares with intervals.icu's list.
"""

import asyncio
import re
import time
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
from cattrs import BaseValidationError

from litestar import Request, Response, get, post
from litestar.datastructures import State
from litestar.exceptions import ClientException, HTTPException, NotFoundException
from litestar.params import FromPath, FromQuery

from skintrackr.caltopo import CaltopoDocument, ExportTooLarge, export_lines, export_points
from skintrackr.clients.blob_store import InvalidRangeError, tracks_key
from skintrackr.clients.intervals import IntervalsError, activity_gpx, merge_streams
from skintrackr.logbook import logbook_entries
from skintrackr.logging import get_logger
from skintrackr.models import ActivitySummary, ExportPreview, LogbookEntry, TrackExportRequest, converter, loads
from skintrackr.server.auth import authenticate_request
from skintrackr.server.errors import fail_with
from skintrackr.server.ingest import (
    AlreadyUploadedError,
    add_track,
    ingest_activity,
    load_strava_export,
    match_strava,
    start_import,
)
from skintrackr.server.services import Services, get_services
from skintrackr.strava import StravaExportError, apply_links, apply_matches
from skintrackr.tracks import (
    EXPORT_POINTS_LIMIT,
    EXPORT_READ_CONCURRENCY,
    EXPORT_TRACKS_LIMIT,
    PMTILES_MEDIA_TYPE,
    BBox,
    MapTracks,
    TrackFilters,
    area_track_ids,
    map_track_ids,
    prefilter_margin_m,
    prefilter_zoom,
    tiles_covering,
)
from skintrackr.vert import year_to_date

logger = get_logger(__name__)

GPX_MEDIA_TYPE = "application/gpx+xml"
GEOJSON_MEDIA_TYPE = "application/geo+json"
EXPORT_MODES = ("whole", "clip")
EXPORT_UNITS = ("ft", "m")
MAX_FOLDER_NAME = 100
MAX_STROKE_WIDTH = 20
NO_TRACKS = "No tracks in this area match the map's filters."
# a Strava export's activities.csv is about 600 bytes an activity
MAX_STRAVA_EXPORT_BYTES = 50_000_000
# intervals.icu activity ids look like `i123456789`
ACTIVITY_ID = re.compile(r"[A-Za-z0-9_-]+")
# logbook keys are activity ids, or `strava:` and a Strava id
LOGBOOK_KEY = re.compile(r"(strava:)?[A-Za-z0-9_-]+")
# track files intervals.icu reads (each optionally gzipped), and the largest accepted
TRACK_SUFFIXES = (".fit", ".tcx", ".gpx")
MAX_TRACK_BYTES = 25_000_000
MAX_FILENAME = 200
NOT_A_TRACK = "Choose a FIT, TCX or GPX file (optionally gzipped)."


def _activity_id(value: str) -> str:
    if not ACTIVITY_ID.fullmatch(value):
        raise ClientException("invalid activity id")
    return value


@get("/api/activity/{activity_id:str}/export")
async def export_track(request: Request, state: State, activity_id: FromPath[str]) -> Response[bytes]:
    """Download one of the athlete's activities as a GPX file: from the archive, else straight from intervals.icu."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    context = {"athlete_id": info.athlete_id, "activity_id": activity_id}

    with fail_with("failed to read archived activity", **context):
        archived = await services.blob_store.read_activity(info.athlete_id, _activity_id(activity_id))
    with fail_with("failed to load Strava matches", **context):
        match = (await services.store.strava_matches(info.athlete_id)).get(activity_id)
    if archived is not None:
        activity, streams = archived
        if match and match.name:
            activity.name = match.name
        with fail_with("failed to export activity", **context):
            track = activity_gpx(activity, merge_streams(streams, skip_unknown=True))
    else:
        with fail_with("failed to fetch intervals.icu API key", **context):
            intervals = await services.intervals_for(info.athlete_id)
        with fail_with("failed to fetch activity", **context):
            activity = await intervals.get_activity(activity_id)
        if match and match.name:
            activity.name = match.name
        with fail_with("failed to export activity", **context):
            track = await intervals.export_activity_gpx(activity)

    return Response(
        track,
        media_type=GPX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="activity-{activity_id}.gpx"'},
    )


@post("/api/activity/{activity_id:str}/persist", status_code=200)
async def persist_activity(request: Request, state: State, activity_id: FromPath[str]) -> dict[str, Any]:
    """Archive one of the athlete's activities (details and streams) and add it to their index."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    context = {"athlete_id": info.athlete_id, "activity_id": activity_id}

    with fail_with("failed to fetch intervals.icu API key", **context):
        intervals = await services.intervals_for(info.athlete_id)
    with fail_with("failed to persist activity", **context):
        await ingest_activity(services, intervals, info.athlete_id, _activity_id(activity_id))
    return {"ok": True, "activityId": activity_id}


@post("/api/import", status_code=202)
async def import_start(request: Request, state: State) -> dict[str, Any]:
    """Start a bulk import of the athlete's activities (if one isn't running); answers with its status."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    start_import(services, info.athlete_id)
    with fail_with("failed to load import status", athlete_id=info.athlete_id):
        status = await services.store.load_import(info.athlete_id)
    # the task may not have saved its first status yet
    status.state = "running"
    return converter.unstructure(status)


@get("/api/import")
async def import_status(request: Request, state: State) -> dict[str, Any]:
    """The athlete's bulk import progress."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    with fail_with("failed to load import status", athlete_id=info.athlete_id):
        status = await services.store.load_import(info.athlete_id)
    return converter.unstructure(status)


@post("/api/strava/import", status_code=200, request_max_body_size=MAX_STRAVA_EXPORT_BYTES)
async def strava_import(request: Request, state: State) -> dict[str, Any]:
    """Match the athlete's activities with their Strava export (the body: its `activities.csv`), which then give
    them their Strava names and ids; replaces an earlier upload. Answers with how they matched."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    export = await request.body()
    with fail_with("failed to import Strava export", athlete_id=info.athlete_id):
        try:
            result = await match_strava(services, info.athlete_id, export)
        except StravaExportError as e:
            raise ClientException(str(e)) from e
    return converter.unstructure(result)


@get("/api/stats/vert")
async def vert_stats(request: Request, state: State, today: FromQuery[date | None] = None) -> dict[str, Any]:
    """The athlete's on-foot vert from Jan 1 to today's date, this year and in previous years, from their index.

    `today` is the athlete's local date (default: the server's, in UTC); it may differ from UTC by a day.
    """
    services = get_services(state)
    info = await authenticate_request(request, services)
    utc_today = datetime.now(UTC).date()
    as_of = today or utc_today
    if abs((as_of - utc_today).days) > 1:
        raise ClientException("today must be within a day of the current date")

    with fail_with("failed to load activities", athlete_id=info.athlete_id):
        activities = await services.store.activities(info.athlete_id)
    return converter.unstructure(year_to_date(activities, as_of))


@get("/api/activities")
async def list_activities(request: Request, state: State) -> dict[str, Any]:
    """The athlete's activity index (in no particular order) and which of them are on the map, for its popups
    and filters: `{"activities", "on_map": [id, ...] (newest first), "map_tracks_omitted"}`."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    with fail_with("failed to load activities", athlete_id=info.athlete_id):
        activities, _, tracks = await _indexed(services, info.athlete_id)
    return {
        "activities": converter.unstructure(activities),
        "on_map": tracks.included,
        "map_tracks_omitted": tracks.omitted,
    }


@get("/api/logbook")
async def logbook(request: Request, state: State) -> dict[str, Any]:
    """Every activity skintrackr knows of for the athlete, newest first, whether or not it has a track or is on
    the map, including those known only from intervals.icu's Strava stubs or their Strava export:
    `{"entries": [LogbookEntry, ...]}`."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    with fail_with("failed to load the logbook", athlete_id=info.athlete_id):
        entries = await _logbook(services, info.athlete_id)
    return {"entries": converter.unstructure(entries)}


def _track_filename(value: str) -> str:
    """An uploaded track's filename (without its folders), if intervals.icu reads its format."""
    name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if len(name) > MAX_FILENAME or not name.lower().removesuffix(".gz").endswith(TRACK_SUFFIXES):
        raise ClientException(NOT_A_TRACK)
    return name


@post("/api/logbook/{key:str}/track", status_code=200, request_max_body_size=MAX_TRACK_BYTES)
async def upload_track(request: Request, state: State, key: FromPath[str], filename: FromQuery[str]) -> dict[str, Any]:
    """Add a track to a logbook entry without one (the body: a FIT, TCX or GPX file, optionally gzipped, named
    `filename`), through intervals.icu (`add_track`). Answers with the key the entry has now and the activities with
    the track: `{"key", "activity_ids"}`."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    context = {"athlete_id": info.athlete_id, "key": key}
    if not LOGBOOK_KEY.fullmatch(key):
        raise ClientException("invalid logbook key")
    name = _track_filename(filename)
    data = await request.body()
    if not data:
        raise ClientException("The file is empty.")

    with fail_with("failed to load the logbook", **context):
        entry = next((e for e in await _logbook(services, info.athlete_id) if e.key == key), None)
    if entry is None:
        raise NotFoundException("That activity isn't in your logbook.")
    if entry.has_track:
        raise HTTPException(status_code=409, detail="This activity already has a track.")
    with fail_with("failed to fetch intervals.icu API key", **context):
        intervals = await services.intervals_for(info.athlete_id)
    with fail_with("failed to upload the track", **context):
        try:
            activity_ids = await add_track(services, intervals, info.athlete_id, entry, name, data)
        except AlreadyUploadedError as e:
            raise HTTPException(status_code=409, detail="intervals.icu already has this file.") from e
        except IntervalsError as e:
            if e.status_code not in (400, 415, 422):
                raise
            raise ClientException(f"intervals.icu couldn't read the file. {NOT_A_TRACK}") from e
    return {"key": activity_ids[0], "activity_ids": activity_ids}


async def _indexed(services: Services, athlete_id: str) -> tuple[list[ActivitySummary], set[str], MapTracks]:
    """An athlete's indexed activities (with their Strava links, and Strava's names and ids), those with a track,
    and the map's tracks."""
    activities = apply_links(await services.store.activities(athlete_id), await services.store.strava_links(athlete_id))
    track_ids = await services.blob_store.track_activity_ids(athlete_id)
    tracks = map_track_ids(activities, track_ids)
    return apply_matches(activities, await services.store.strava_matches(athlete_id)), track_ids, tracks


async def _logbook(services: Services, athlete_id: str) -> list[LogbookEntry]:
    """An athlete's logbook (`logbook_entries`)."""
    activities, track_ids, tracks = await _indexed(services, athlete_id)
    stubs = await services.store.strava_stubs(athlete_id)
    strava = await load_strava_export(services.blob_store, athlete_id) or []
    return logbook_entries(activities, track_ids, tracks.included, stubs=stubs, strava=strava)


@get("/api/tracks.pmtiles")
async def map_tracks(request: Request, state: State) -> Response[bytes]:
    """The athlete's map tracks (PMTiles), whole or the byte range the `Range` header asks for.

    404 until the athlete has a track. The ETag changes with every rebuild, which the map's PMTiles client
    watches for.
    """
    services = get_services(state)
    info = await authenticate_request(request, services)
    with fail_with("failed to read map tracks", athlete_id=info.athlete_id):
        try:
            tracks = await services.blob_store.get_range(tracks_key(info.athlete_id), request.headers.get("range"))
        except InvalidRangeError as e:
            raise HTTPException(status_code=416, detail="range not satisfiable") from e
    if tracks is None:
        raise NotFoundException("no map tracks yet")
    # private, no-cache: browsers revalidate, and never share one athlete's tracks with another
    headers = {"Accept-Ranges": "bytes", "ETag": tracks.etag, "Cache-Control": "private, no-cache"}
    if tracks.content_range:
        headers["Content-Range"] = tracks.content_range
    return Response(
        tracks.body,
        media_type=PMTILES_MEDIA_TYPE,
        status_code=206 if tracks.content_range else 200,
        headers=headers,
    )


async def _export_request(request: Request) -> tuple[TrackExportRequest, BBox]:
    """The export request in the body, validated, and its area.

    Raises:
        ClientException: The body isn't a valid export request.
    """
    try:
        export = loads(await request.body(), TrackExportRequest)
    except (ValueError, TypeError, BaseValidationError) as e:
        raise ClientException("invalid export request") from e
    try:
        bbox = BBox.from_list(export.bbox)
    except ValueError as e:
        raise ClientException("invalid area") from e
    export.folder = (export.folder or "").strip()[:MAX_FOLDER_NAME] or None
    if export.mode not in EXPORT_MODES or export.units not in EXPORT_UNITS:
        raise ClientException("invalid export request")
    if not 1 <= export.stroke_width <= MAX_STROKE_WIDTH:
        raise ClientException("invalid export request")
    if export.activity_ids is not None:
        export.activity_ids = list(dict.fromkeys(export.activity_ids))
    return export, bbox


async def export_candidates(services: Services, athlete_id: str, export: TrackExportRequest, bbox: BBox) -> list[str]:
    """The map's tracks that pass the export's filters and may meet its area, newest first.

    Read from the athlete's map archive (`tracks.pmtiles`): the tiles covering the area, at the deepest zoom where
    they're few, with the area grown by how far those tiles' simplified tracks can be from the full ones. So no
    track in the area is missed, and only a track passing within a few metres of it can be extra.
    """
    zoom = prefilter_zoom(bbox)
    equatorward = 0.0 if bbox.south <= 0 <= bbox.north else min(abs(bbox.south), abs(bbox.north))
    grown = bbox.expanded(prefilter_margin_m(zoom, equatorward))
    tiles = await services.blob_store.read_track_tiles(athlete_id, tiles_covering(grown, zoom))
    filters = TrackFilters(sports=frozenset(export.sports), date_from=export.date_from, date_to=export.date_to)
    return await asyncio.to_thread(area_track_ids, tiles, grown, filters)


@post("/api/activities/export/preview", status_code=200)
async def export_preview(request: Request, state: State) -> dict[str, Any]:
    """The tracks an export of an area would hold: `{"activity_ids": [...] (newest first), "limit"}`."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    export, bbox = await _export_request(request)
    with fail_with("failed to find tracks", athlete_id=info.athlete_id):
        ids = await export_candidates(services, info.athlete_id, export, bbox)
    return converter.unstructure(ExportPreview(activity_ids=ids, limit=EXPORT_TRACKS_LIMIT))


@post("/api/activities/export", status_code=200)
async def export_tracks(request: Request, state: State) -> Response[bytes]:
    """Download the full-detail tracks in an area (or the chosen ones, `activity_ids`) as a CalTopo GeoJSON file
    (`X-Track-Count`: how many)."""
    services = get_services(state)
    info = await authenticate_request(request, services)
    export, bbox = await _export_request(request)
    context = {"athlete_id": info.athlete_id, "mode": export.mode}
    started = time.monotonic()

    with fail_with("failed to find tracks", **context):
        # chosen ids need no ownership check: they're looked up in the athlete's own index and archive
        ids = export.activity_ids
        if ids is None:
            ids = await export_candidates(services, info.athlete_id, export, bbox)
        activities = await services.store.activities(info.athlete_id)
        index = {a.id: a for a in apply_matches(activities, await services.store.strava_matches(info.athlete_id))}
    if not ids:
        raise ClientException(NO_TRACKS)
    if len(ids) > EXPORT_TRACKS_LIMIT:
        narrow = "Choose fewer tracks." if export.activity_ids is not None else "Narrow the area or the map's filters."
        raise ClientException(f"{len(ids)} tracks: exports are limited to {EXPORT_TRACKS_LIMIT}. {narrow}")

    slots = asyncio.Semaphore(EXPORT_READ_CONCURRENCY)
    points = 0

    async def build(activity_id: str) -> tuple[ActivitySummary, list[np.ndarray]] | None:
        nonlocal points
        summary = index.get(activity_id)
        async with slots:
            archived = await services.blob_store.read_activity(info.athlete_id, activity_id)
            if summary is None or archived is None:  # deleted since the map's archive was built
                return None
            activity, streams = archived
            lines = await asyncio.to_thread(lambda: export_lines(export_points(activity, streams), bbox, export.mode))
        points += sum(len(line) for line in lines)
        if points > EXPORT_POINTS_LIMIT:
            raise ExportTooLarge(points, EXPORT_POINTS_LIMIT)
        return (summary, lines) if lines else None

    document = CaltopoDocument(info.athlete_id, export.folder, EXPORT_POINTS_LIMIT)
    with fail_with("failed to export tracks", **context):
        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(build(activity_id)) for activity_id in ids]
            built = [result for task in tasks if (result := task.result())]
            for summary, lines in sorted(built, key=lambda b: (b[0].start_date_local, b[0].id)):
                document.add_track(
                    summary,
                    lines,
                    export.styles.get(summary.type),
                    units=export.units,
                    stroke_width=export.stroke_width,
                    clipped_to=bbox if export.mode == "clip" else None,
                )
        except* ExportTooLarge:
            raise ClientException(
                f"This export is too large (more than {EXPORT_POINTS_LIMIT:,} points). Clip to the area, or narrow it "
                "or the filters."
            ) from None
    if not document.tracks:
        raise ClientException(NO_TRACKS)

    body = document.to_bytes()
    logger.info(
        "exported tracks",
        extra={
            **context,
            "tracks": document.tracks,
            "points": document.points,
            "bytes": len(body),
            "seconds": round(time.monotonic() - started, 2),
        },
    )
    filename = f"skintrackr-tracks-{datetime.now(UTC).date().isoformat()}.json"
    return Response(
        body,
        media_type=GEOJSON_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Track-Count": str(document.tracks),
        },
    )


api_handlers = [
    export_track,
    persist_activity,
    import_start,
    import_status,
    strava_import,
    vert_stats,
    list_activities,
    logbook,
    upload_track,
    map_tracks,
    export_preview,
    export_tracks,
]
