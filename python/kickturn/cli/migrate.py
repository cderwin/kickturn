"""`kickturn migrate ...`: one-off data migrations.

Each migration is a subcommand. Migrations stay here after they've run (so they can be re-run or read later),
and may be cleaned up in the distant future. Each reads its settings from the environment.
"""

import asyncio
from collections.abc import Awaitable, Callable

import attrs
import click
import httpx
from redis.asyncio import Redis

from kickturn.clients.blob_store import BlobStore, legacy_prefix
from kickturn.clients.intervals import HTTP_TIMEOUT, IntervalsClient, IntervalsError
from kickturn.clients.store import NotFoundError, Store
from kickturn.config import DEFAULT_BUCKET_NAME, BlobStorageConfig, Config
from kickturn.logging import configure_logging
from kickturn.server.ingest import build_tracks, refresh_strava_stubs, refresh_summaries
from kickturn.server.services import build_intervals

# activities whose tracks are written at once by `build-tracks`
TRACK_CONCURRENCY = 8


@click.group()
def migrate() -> None:
    """One-off data migrations (they stay available after they've run)."""
    configure_logging()


@migrate.command("legacy-layout")
@click.option("--athlete", "athlete_id", required=True, help="Athlete id the former layout is keyed by.")
@click.option("--allow-missing", is_flag=True, help="Delete even if some activities aren't in the new layout.")
@click.option("--yes", is_flag=True, help="Don't ask for confirmation.")
def legacy_layout(athlete_id: str, allow_missing: bool, yes: bool) -> None:
    """Delete an athlete's `activities/{athlete}/` archive (the Go server's metadata JSON and GPX), once every
    activity in it is archived in the new layout.

    Written for the move to the `athletes/` layout (run the athlete's import first). Since the move to
    intervals.icu, whose activity ids differ, activities in the former layout are never in the new one: pass
    `--allow-missing`, or use `intervals-reset`, which deletes both layouts.
    """
    store = BlobStore.build(BlobStorageConfig.from_env())

    async def compare() -> tuple[set[str], set[str]]:
        return await store.legacy_activity_ids(athlete_id), await store.archived_activity_ids(athlete_id)

    legacy, archived = asyncio.run(compare())
    if not legacy:
        click.echo(f"nothing under {legacy_prefix(athlete_id)}")
        return
    missing = sorted(legacy - archived)
    if missing and not allow_missing:
        shown = ", ".join(missing[:20]) + (", ..." if len(missing) > 20 else "")
        raise click.ClickException(
            f"{len(missing)} of {len(legacy)} activities aren't archived in the new layout yet: {shown}. "
            "Finish the athlete's import; if they were deleted since, pass --allow-missing."
        )
    if not yes:
        click.confirm(f"Delete everything under {legacy_prefix(athlete_id)} ({len(legacy)} activities)?", abort=True)
    deleted = asyncio.run(store.delete_prefix(legacy_prefix(athlete_id)))
    click.echo(f"deleted {deleted} objects under {legacy_prefix(athlete_id)}")


def _with_store[T](config: Config, action: Callable[[Store], Awaitable[T]]) -> T:
    """Run `action` against a Store on the configured Redis, in its own event loop."""

    async def run() -> T:
        redis = Redis.from_url(config.redis_url, decode_responses=True)
        try:
            return await action(Store(redis=redis, secret=config.secret))
        finally:
            await redis.aclose()

    return asyncio.run(run())


@migrate.command("intervals-reset")
@click.option("--yes", is_flag=True, help="Don't ask for confirmation.")
def intervals_reset(yes: bool) -> None:
    """Delete everything in the bucket and every kickturn key in Redis, for a fresh start.

    Written for the move to intervals.icu (2026-11), whose ids differ from everything stored before. Other keys
    in the Redis database are left alone. Safe to re-run.
    """
    config = Config.from_env()
    blob_store = BlobStore.build(config.blob_storage)
    objects = asyncio.run(blob_store.list_keys(""))
    keys = _with_store(config, lambda store: store.app_keys())
    click.echo(f"bucket {blob_store.bucket}: {len(objects)} objects; redis: {len(keys)} kickturn keys")
    if not objects and not keys:
        click.echo("nothing to delete")
        return
    if not yes:
        click.confirm("Delete all of them?", abort=True)
    deleted_objects = asyncio.run(blob_store.delete_prefix(""))
    deleted_keys = _with_store(config, lambda store: store.delete_everything())
    click.echo(f"deleted {deleted_objects} objects and {deleted_keys} keys")


async def _write_tracks(blob_store: BlobStore, athlete_id: str) -> int:
    """Write the track of every activity archived for an athlete, from its streams; returns how many were read."""
    activity_ids = await blob_store.archived_activity_ids(athlete_id)
    limit = asyncio.Semaphore(TRACK_CONCURRENCY)

    async def write(activity_id: str) -> None:
        async with limit:
            archived = await blob_store.read_activity(athlete_id, activity_id)
            if archived is not None:
                await blob_store.save_track(athlete_id, *archived)

    await asyncio.gather(*(write(activity_id) for activity_id in activity_ids))
    return len(activity_ids)


@migrate.command("build-tracks")
@click.option("--athlete", "athlete_ids", multiple=True, help="Only this athlete (repeatable; default: every connected one).")
def build_tracks_command(athlete_ids: tuple[str, ...]) -> None:
    """Write `track.geojson.gz` for every archived activity, then build each athlete's map tracks.

    Written for the activity map (2026-11): tracks are derived from the archived streams, which were archived
    before tracks existed. Rewrites every track and archive, so it's safe to re-run (e.g. after changing how
    tracks are simplified).
    """
    config = Config.from_env()
    blob_store = BlobStore.build(config.blob_storage)
    athletes = list(athlete_ids) or _with_store(config, lambda store: store.connected_athletes())
    for athlete_id in athletes:
        activities = asyncio.run(_write_tracks(blob_store, athlete_id))
        tracks = _with_store(config, lambda store: build_tracks(store, blob_store, athlete_id))
        omitted = f", {tracks.omitted} older ones left off the map" if tracks.omitted else ""
        click.echo(f"{athlete_id}: {activities} archived activities, {len(tracks.included)} tracks on the map{omitted}")


@migrate.command("refresh-summaries")
@click.option("--athlete", "athlete_ids", multiple=True, help="Only this athlete (repeatable; default: every connected one).")
def refresh_summaries_command(athlete_ids: tuple[str, ...]) -> None:
    """Rewrite each indexed activity's summary from intervals.icu's activity list, where it differs.

    Written for Strava links (2026-11): `strava_id` joined the index's summaries, and intervals.icu matches
    activities with Strava's after they're archived, so it comes from the list rather than the archive. Run it
    again for Strava exports (2026-11): `start_date` (UTC), which uploads are matched by, joined them too. One list
    request per athlete, paced like other background work; safe to re-run.
    """

    async def refresh(store: Store, intervals: IntervalsClient, athlete_id: str) -> str:
        return f"{await refresh_summaries(store, intervals, athlete_id)} summaries rewritten"

    _for_each_athlete(athlete_ids, refresh)


@migrate.command("strava-stubs")
@click.option("--athlete", "athlete_ids", multiple=True, help="Only this athlete (repeatable; default: every connected one).")
def strava_stubs_command(athlete_ids: tuple[str, ...]) -> None:
    """Save every activity intervals.icu lists but doesn't serve (synced from Strava), for the logbook.

    Written for the logbook (2026-12): imports and syncs used to drop these stubs; now they keep them in
    `athlete:{id}:strava-stubs`, but syncs see only their window. One list request per athlete, paced like other
    background work; safe to re-run.
    """

    async def refresh(store: Store, intervals: IntervalsClient, athlete_id: str) -> str:
        return f"{await refresh_strava_stubs(store, intervals, athlete_id)} Strava stubs saved"

    _for_each_athlete(athlete_ids, refresh)


@migrate.command("copy-bucket")
@click.option("--from", "source", default="skintrackr-storage", show_default=True, help="Bucket to copy.")
@click.option("--to", "destination", default=DEFAULT_BUCKET_NAME, show_default=True, help="Existing bucket to fill.")
def copy_bucket(source: str, destination: str) -> None:
    """Copy every object into another bucket, then check they all arrived.

    Written for the rename to Kickturn (2026-12), since buckets can't be renamed. `S3_BUCKET_NAME` is ignored, and
    the credentials need access to both buckets. Copies only what's missing or has changed in the source since, and
    deletes nothing, so it's safe to re-run: run it again after switching the server over, for anything archived
    in between.
    """
    if source == destination:
        raise click.UsageError("--from and --to are the same bucket")
    config = BlobStorageConfig.from_env()
    from_store = BlobStore.build(attrs.evolve(config, bucket_name=source))
    to_store = BlobStore.build(attrs.evolve(config, bucket_name=destination))
    result = asyncio.run(to_store.copy_from(from_store))
    click.echo(f"{source} -> {destination}: copied {result.copied} of {result.total} objects")
    if result.bad:
        shown = ", ".join(result.bad[:20]) + (", ..." if len(result.bad) > 20 else "")
        raise click.ClickException(f"{len(result.bad)} objects are missing or the wrong size in {destination}: {shown}")
    click.echo(f"all {result.total} are in {destination}")


def _for_each_athlete(
    athlete_ids: tuple[str, ...], action: Callable[[Store, IntervalsClient, str], Awaitable[str]]
) -> None:
    """Run `action` for each athlete given (default: every connected one) with a paced client using their API key,
    echoing what it returns, or why it failed."""
    config = Config.from_env()

    async def run(store: Store) -> None:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as http:
            intervals = build_intervals(config, http).in_background()
            for athlete_id in list(athlete_ids) or await store.connected_athletes():
                try:
                    client = intervals.with_api_key(await store.fetch_api_key(athlete_id))
                    outcome = await action(store, client, athlete_id)
                except (IntervalsError, NotFoundError) as e:
                    click.echo(f"{athlete_id}: failed: {e}")
                    continue
                click.echo(f"{athlete_id}: {outcome}")

    _with_store(config, run)
