"""An athlete's logbook: every activity skintrackr knows of, whether or not it has a track or is on the map.

Entries (`LogbookEntry`) are built on each request from the activity index (with Strava's names and ids already
applied, `strava.apply_matches`), the archive's tracks and the map's selection; nothing about the logbook is stored.
"""

from collections.abc import Iterable

from skintrackr.models import ActivitySummary, LogbookEntry

INTERVALS = "intervals"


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


def sort_entries(entries: Iterable[LogbookEntry]) -> list[LogbookEntry]:
    """Entries newest first (by local start, then key)."""
    return sorted(entries, key=lambda e: (e.start_date_local, e.key), reverse=True)


def logbook_entries(index: Iterable[ActivitySummary], track_ids: set[str], on_map: Iterable[str]) -> list[LogbookEntry]:
    """An athlete's logbook, newest first.

    Args:
        index: Their indexed activities, with Strava's names and ids applied.
        track_ids: The activities whose archive has a track.
        on_map: The activities on the map.
    """
    shown = set(on_map)
    return sort_entries(indexed_entry(s, s.id in track_ids, s.id in shown) for s in index)
