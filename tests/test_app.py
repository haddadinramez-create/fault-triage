"""Tests for the Morning Fault Queue app logic (no Streamlit server needed)."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import app  # noqa: E402
import book_service as bs  # noqa: E402
import sort_overnight as so  # noqa: E402

SLOTS = ROOT / "tests" / "data" / "sample_slots.csv"
FAULTS = ROOT / "tests" / "data" / "sample_faults.xlsx"


@pytest.fixture
def outputs(tmp_path):
    faults = pd.read_excel(FAULTS)
    faults.insert(0, "message_id", [f"M-{i}" for i in range(1, len(faults) + 1)])
    src = tmp_path / "faults.xlsx"
    faults.to_excel(src, index=False)
    sorted_path = tmp_path / "sorted_overnight_test.xlsx"
    so.write_output(so.sort_rows(so.read_input([src])), sorted_path)
    # The sample week is small, so give it three crews' worth of slots.
    base = pd.read_csv(SLOTS)
    crews = [
        base.assign(
            slot_id=base["slot_id"] + f"-C{i}",
            technician_id=base["technician_id"].astype(str) + f"-C{i}",
            bay_id=base["bay_id"].astype(str) + f"-C{i}",
        )
        for i in range(3)
    ]
    slots_csv = tmp_path / "slots.csv"
    pd.concat(crews).to_csv(slots_csv, index=False)
    plan = bs.book_two_weeks(bs.read_faults(sorted_path), bs.read_slots(slots_csv))
    booked_path = tmp_path / "booked_service_test.xlsx"
    bs.write_output(plan, booked_path)
    return tmp_path, sorted_path, booked_path


@pytest.fixture
def queue(outputs):
    _, sorted_path, booked_path = outputs
    bookings, slots_left = app.load_bookings(booked_path)
    q = app.build_queue(bookings, app.load_unbooked(sorted_path, bookings), pd.DataFrame())
    return q, slots_left


def test_latest_file_picks_newest(outputs):
    folder, sorted_path, booked_path = outputs
    assert app.latest_file([folder], "booked_service") == booked_path
    assert app.latest_file([folder], "sorted_overnight") == sorted_path
    assert app.latest_file([folder / "missing"], "booked_service") is None


def test_queue_is_ordered_by_tag_then_slot(queue):
    q, _ = queue
    ranks = q["tag"].map({t: i for i, t in enumerate(app.TAGS)}).tolist()
    assert ranks == sorted(ranks)
    for _, part in q.groupby("tag"):
        starts = part["start"].dropna().tolist()
        assert starts == sorted(starts)


def test_assumed_slots_are_flagged_and_counted(queue):
    q, _ = queue
    assert q.loc[q["assumed_slot"], "slot_id"].str.endswith("-NW").all()
    counts = app.summary_counts(q)
    assert counts["next_week"] == counts["assumed"] > 0
    assert counts["this_week"] + counts["next_week"] + counts["not_booked"] == len(q)


def test_filters(queue):
    q, _ = queue
    only = app.apply_filters(q, ["routine"], ["remote_software_fix"], None)
    assert set(only["tag"]) == {"routine"} and set(only["fix_path"]) == {"remote_software_fix"}
    day = q["start"].dropna().min().date()
    one_day = app.apply_filters(q, app.TAGS, list(app.FIX_LABELS), (day, day))
    assert (one_day["start"].dt.date == day).all()


def test_pasted_fault_is_triaged_and_booked_in_a_free_slot(queue, tmp_path):
    q, slots_left = queue
    row = app.triage_and_book("NEW-1", "NONE", "Brake pedal sinks to the floor", slots_left, q)
    assert (row["tag"], row["fix_path"]) == ("safety_urgent", "tow_same_day")
    assert row["slot_type"] == "service_center_bay"
    assert row["slot_id"] not in set(q["slot_id"].dropna())
    path = tmp_path / app.ADDITIONS_FILE
    app.save_addition(path, row)
    added = app.load_additions(path)
    q2 = app.build_queue(q.drop(columns=["assumed_slot"]), pd.DataFrame(), added)
    assert "NEW-1" in set(q2["message_id"])


def test_pasted_fault_skips_clashing_technician(queue):
    q, slots_left = queue
    slot = slots_left.sort_values("start").iloc[0]
    # Book that technician at that time already: the next free slot must avoid it.
    busy = pd.DataFrame([{**slot.to_dict(), "slot_id": "OTHER", "message_id": "X"}])
    q2 = pd.concat([q, busy], ignore_index=True)
    chosen = app.next_free_slot(slot["slot_type"], slots_left, q2)
    if chosen is not None and pd.notna(slot["technician_id"]):
        assert not (
            chosen["technician_id"] == slot["technician_id"]
            and chosen["start"] < slot["end"]
            and slot["start"] < chosen["end"]
        )


def test_pasted_fault_rejects_duplicates_and_blanks(queue):
    q, slots_left = queue
    existing = q["message_id"].iloc[0]
    with pytest.raises(ValueError, match="already in the queue"):
        app.triage_and_book(existing, "NONE", "Rattle", slots_left, q)
    with pytest.raises(ValueError, match="message_id is required"):
        app.triage_and_book(" ", "NONE", "Rattle", slots_left, q)
    with pytest.raises(Exception):
        app.triage_and_book("NEW-2", "NONE", "   ", slots_left, q)


def test_assumed_rows_are_highlighted(queue):
    q, _ = queue
    styled = app._table(q)
    styled._compute()
    highlighted = {row for (row, _), css in styled.ctx.items() if css}
    assert highlighted == set(q.index[q["assumed_slot"]])
