"""An athlete's logbook: every activity skintrackr knows of, whether or not it has a track or is on the map.

Entries (`LogbookEntry`) are built on each request; nothing about the logbook is stored. They come from:

- `intervals`: the activity index (with Strava's names and ids already applied, `strava.apply_matches`), the
  archive's tracks and the map's selection.
- `intervals-stub`: activities intervals.icu lists but doesn't serve (synced to it from Strava; `Store.strava_stubs`),
  so they have no track. A stub has little more than its id, which is its Strava id, and its local start. Each is
  paired with the Strava export's activity of that id, if the index didn't match it, whose name, type and numbers it
  takes. Stubs of an indexed activity's Strava id, or starting within `MATCH_TOLERANCE` of one (local times), are
  left out: that activity is the same one, recorded by a device.
- `strava-export`: the Strava export's activities that matched neither an indexed activity nor a stub. The export
  has only their UTC start, so their `start_date_local` is empty (the browser shows them in its own timezone).
"""

from bisect import bisect_left
from collections.abc import Iterable
from datetime import datetime

from attrs import evolve

from skintrackr.models import ActivitySummary, LogbookEntry
from skintrackr.strava import MATCH_TOLERANCE, StravaActivity, match_activities

INTERVALS = "intervals"
INTERVALS_STUB = "intervals-stub"
STRAVA_EXPORT = "strava-export"
STRAVA_KEY_PREFIX = "strava:"
# the export's UTC starts, as intervals.icu writes `start_date`
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def indexed_entry(summary: ActivitySummary, has_track: bool, on_map: bool) -> LogbookEntry:
    """The logbook entry of an indexed activity."""
    return LogbookEntry(
        key=summary.id,
        name=summary.name,
        type=summary.type,
        start_date=summary.start_date,
        start_date_local=summary.start_date_local,
        distance=summary.distance,
        total_elevation_gain=summary.total_elevation_gain,
        moving_time=summary.moving_time,
        source=summary.source,
        intervals_id=summary.id,
        strava_id=summary.strava_id,
        has_track=has_track,
        on_map=on_map,
        origin=INTERVALS,
    )


def stub_entry(stub: ActivitySummary, strava: StravaActivity | None) -> LogbookEntry:
    """The logbook entry of a Strava stub, with what its Strava activity (if it paired with one) says."""
    entry = indexed_entry(stub, has_track=False, on_map=False)
    entry = evolve(entry, origin=INTERVALS_STUB)
    if strava is None:
        return entry
    return evolve(
        entry,
        name=strava.name or entry.name,
        type=entry.type or strava.type,
        strava_id=strava.id,
        distance=entry.distance or strava.distance,
        total_elevation_gain=entry.total_elevation_gain or strava.elevation_gain,
        moving_time=entry.moving_time or strava.moving_time,
    )


def strava_entry(activity: StravaActivity) -> LogbookEntry:
    """The logbook entry of an activity known only from the Strava export."""
    return LogbookEntry(
        key=f"{STRAVA_KEY_PREFIX}{activity.id}",
        name=activity.name,
        type=activity.type,
        start_date=activity.start.strftime(UTC_FORMAT),
        distance=activity.distance,
        total_elevation_gain=activity.elevation_gain,
        moving_time=activity.moving_time,
        source="STRAVA",
        strava_id=activity.id,
        origin=STRAVA_EXPORT,
    )


def _sort_key(entry: LogbookEntry) -> tuple[str, str]:
    # Strava-only entries have no local start: their UTC start stands in (off by the timezone at most)
    return (entry.start_date_local or entry.start_date.rstrip("Z"), entry.key)


def sort_entries(entries: Iterable[LogbookEntry]) -> list[LogbookEntry]:
    """Entries newest first (by local start, then key)."""
    return sorted(entries, key=_sort_key, reverse=True)


def _stub_strava_id(stub: ActivitySummary) -> str:
    """A stub's Strava id: intervals.icu lists Strava's activities by their Strava ids."""
    return stub.strava_id or (stub.id if stub.id.isdigit() else "")


def _local_start(summary: ActivitySummary) -> datetime | None:
    try:
        return datetime.fromisoformat(summary.start_date_local) if summary.start_date_local else None
    except ValueError:
        return None


def _near(starts: list[datetime], start: datetime | None) -> bool:
    """Whether `start` is within `MATCH_TOLERANCE` of one of `starts` (sorted)."""
    if start is None:
        return False
    i = bisect_left(starts, start - MATCH_TOLERANCE)
    return i < len(starts) and starts[i] <= start + MATCH_TOLERANCE


def logbook_entries(
    index: Iterable[ActivitySummary],
    track_ids: set[str],
    on_map: Iterable[str],
    stubs: Iterable[ActivitySummary] = (),
    strava: Iterable[StravaActivity] = (),
) -> list[LogbookEntry]:
    """An athlete's logbook, newest first (see the module docstring).

    Args:
        index: Their indexed activities, with Strava's names and ids applied.
        track_ids: The activities whose archive has a track.
        on_map: The activities on the map.
        stubs: The activities intervals.icu lists but doesn't serve.
        strava: The activities in their Strava export, if they uploaded one.
    """
    index = list(index)
    shown = set(on_map)
    entries = [indexed_entry(s, s.id in track_ids, s.id in shown) for s in index]

    indexed_strava = {s.strava_id for s in index if s.strava_id}
    remaining = [a for a in strava if a.id not in indexed_strava]
    starts = sorted(start for s in index if (start := _local_start(s)))
    stubs = [evolve(s, strava_id=_stub_strava_id(s)) for s in stubs]
    # a stub of an indexed activity (by Strava id or start) is that activity, recorded by a device
    stubs = [s for s in stubs if s.strava_id not in indexed_strava and not _near(starts, _local_start(s))]

    by_id = {a.id: a for a in remaining}
    paired = match_activities(stubs, remaining)
    # by Strava id (the export's activities left after the index's matches); the rest keep their own Strava id
    entries += [stub_entry(s, by_id.get(paired[s.id].strava_id) if s.id in paired else None) for s in stubs]
    paired_ids = {match.strava_id for match in paired.values()}
    entries += [strava_entry(a) for a in remaining if a.id not in paired_ids]
    return sort_entries(entries)
