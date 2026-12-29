from datetime import UTC, datetime

from skintrackr.logbook import logbook_entries
from skintrackr.models import ActivitySummary, LogbookEntry
from skintrackr.strava import StravaActivity


def test_entries_newest_first_with_track_and_map_flags() -> None:
    index = [
        ActivitySummary(id="i1", name="Skin", type="BackcountrySki", start_date_local="2025-01-01T09:00:00", source="SUUNTO"),
        ActivitySummary(id="i2", type="Ride", start_date_local="2026-01-01T09:00:00", strava_id="77"),
        ActivitySummary(id="i3", type="WeightTraining", start_date_local="2026-02-01T09:00:00", source="MANUAL"),
    ]
    entries = logbook_entries(index, track_ids={"i1", "i2"}, on_map=["i2"])
    assert [e.key for e in entries] == ["i3", "i2", "i1"]
    assert entries[1] == LogbookEntry(
        key="i2",
        type="Ride",
        start_date_local="2026-01-01T09:00:00",
        intervals_id="i2",
        strava_id="77",
        has_track=True,
        on_map=True,
    )
    assert (entries[0].has_track, entries[0].on_map, entries[0].source) == (False, False, "MANUAL")
    assert (entries[2].has_track, entries[2].on_map, entries[2].name) == (True, False, "Skin")


def test_empty_index() -> None:
    assert logbook_entries([], set(), []) == []


def at(day: int, hour: int = 17, minute: int = 0) -> datetime:
    return datetime(2024, 1, day, hour, minute, tzinfo=UTC)


def stub(strava_id: str, day: int, hour: int = 9, minute: int = 0) -> ActivitySummary:
    """A stub as intervals.icu lists it: its Strava id, its local start and its source."""
    return ActivitySummary(id=strava_id, start_date_local=f"2024-01-{day:02}T{hour:02}:{minute:02}:00", source="STRAVA")


def test_strava_stubs_and_export_rows() -> None:
    index = [
        ActivitySummary(id="i1", start_date="2024-01-10T17:00:00Z", start_date_local="2024-01-10T09:00:00", strava_id="9001"),
        ActivitySummary(id="i2", start_date_local="2024-01-11T09:00:00"),
    ]
    stubs = [
        stub("9003", 12),  # pairs with the export's 9003
        stub("9001", 10),  # i1's Strava activity: left out
        stub("9005", 11, 9, 4),  # within 10 minutes of i2: the same activity, left out
        stub("9006", 20),  # not in the export
    ]
    export = [
        StravaActivity(id="9001", name="Indexed", start=at(10)),  # already i1's
        StravaActivity(id="9003", name="Ski tour", start=at(12), type="BackcountrySki", distance=8000.0, elevation_gain=900.0, moving_time=7200),
        StravaActivity(id="9004", name="Manual tour", start=at(16), type="BackcountrySki", elevation_gain=1200.0),
    ]

    entries = logbook_entries(index, set(), [], stubs=stubs, strava=export)

    assert [(e.key, e.origin) for e in entries] == [
        ("9006", "intervals-stub"),
        ("strava:9004", "strava-export"),
        ("9003", "intervals-stub"),
        ("i2", "intervals"),
        ("i1", "intervals"),
    ]
    paired = entries[2]
    assert (paired.name, paired.type, paired.strava_id, paired.intervals_id) == ("Ski tour", "BackcountrySki", "9003", "9003")
    assert (paired.distance, paired.total_elevation_gain, paired.moving_time, paired.has_track) == (8000.0, 900.0, 7200, False)
    assert entries[1] == LogbookEntry(
        key="strava:9004",
        name="Manual tour",
        type="BackcountrySki",
        start_date="2024-01-16T17:00:00Z",
        total_elevation_gain=1200.0,
        source="STRAVA",
        strava_id="9004",
        origin="strava-export",
    )
    assert (entries[0].strava_id, entries[0].name, entries[0].start_date_local) == ("9006", "", "2024-01-20T09:00:00")
