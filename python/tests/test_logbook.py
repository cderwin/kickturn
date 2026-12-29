from skintrackr.logbook import logbook_entries
from skintrackr.models import ActivitySummary, LogbookEntry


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
