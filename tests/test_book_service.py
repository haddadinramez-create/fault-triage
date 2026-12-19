import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
SLOTS = ROOT / "tests" / "data" / "sample_slots.csv"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


so = sys.modules.get("sort_overnight") or _load("sort_overnight")
bs = _load("book_service")

FAULTS = [
    # message_id, received_at, tag, fix_path
    ("M-1", "2026-11-15T20:00:00", "safety_urgent", "tow_same_day"),
    ("M-2", "2026-11-15T18:00:00", "safety_urgent", "tow_same_day"),
    ("M-3", "2026-11-15T19:00:00", "soon", "service_center_this_week"),
    ("M-4", "2026-11-15T21:00:00", "soon", "service_center_this_week"),
    ("M-5", "2026-11-15T18:30:00", "routine", "remote_software_fix"),
    ("M-6", "2026-11-15T18:40:00", "routine", "mobile_tech_driveway"),
    ("M-7", "2026-11-15T18:50:00", "routine", "mobile_tech_driveway"),
]


@pytest.fixture
def sorted_file(tmp_path):
    path = tmp_path / "sorted_overnight.xlsx"
    df = pd.DataFrame(FAULTS, columns=["message_id", "received_at", "tag", "fix_path"])
    df.insert(0, "excel_row", range(2, len(df) + 2))
    df.insert(0, "source_file", "batch.csv")
    df.to_excel(path, sheet_name="sorted", index=False)
    return path


@pytest.fixture
def plan(sorted_file):
    return bs.book(bs.read_faults(sorted_file), bs.read_slots(SLOTS))


def _slot(plan, mid):
    row = plan.bookings[plan.bookings["fault_id"] == mid]
    return row["slot_id"].iloc[0] if len(row) else None


def test_urgent_book_first_earliest_fault_gets_earliest_bay(plan):
    assert _slot(plan, "M-2") == "S-02"  # received first, 07:00 slot
    assert _slot(plan, "M-1") == "S-01"


def test_soon_gets_leftover_bays_then_rolls_to_next_week(plan):
    assert _slot(plan, "M-3") == "S-03"
    assert plan.next_week["fault_id"].tolist() == ["M-4", "M-7"]


def test_routine_goes_to_matching_slot_type(plan):
    assert _slot(plan, "M-5") in {"S-04", "S-05"}
    assert _slot(plan, "M-6") == "S-06"  # only one mobile slot; M-6 came first
    assert _slot(plan, "M-7") is None


def test_closed_and_callback_slots_are_not_used(plan):
    assert not plan.bookings["slot_id"].isin(["S-07", "S-08"]).any()
    assert "S-08" not in plan.slots_left["slot_id"].tolist()  # closed: not open


def test_report_adds_up(plan):
    total = plan.report[plan.report["tag"] == "TOTAL"].iloc[0]
    assert total["faults"] == 7
    assert total["booked_this_week"] == 5
    assert total["next_week"] == 2
    slots = plan.report.attrs["slots"].set_index("slot_type")
    assert slots.loc["service_center_bay", "slots_left"] == 0
    assert slots.loc["remote_ota_or_diagnostic", "slots_left"] == 1


def test_technician_is_never_double_booked(tmp_path, sorted_file):
    slots = tmp_path / "slots.csv"
    slots.write_text(
        "slot_id,slot_date,slot_start_time,duration_minutes,slot_type,bay_id,technician_id\n"
        "A,2026-11-16,08:00,90,service_center_bay,BAY-01,TECH-01\n"
        "B,2026-11-16,09:00,60,service_center_bay,BAY-02,TECH-01\n"
        "C,2026-11-16,10:00,60,service_center_bay,BAY-01,TECH-02\n"
    )
    plan = bs.book(bs.read_faults(sorted_file), bs.read_slots(slots))
    assert set(plan.bookings["slot_id"]) == {"A", "C"}


def test_check_catches_a_double_booked_slot():
    start, end = pd.Timestamp("2026-11-16 08:00"), pd.Timestamp("2026-11-16 09:00")
    bad = pd.DataFrame(
        {
            "fault_id": ["M-1", "M-2"],
            "slot_id": ["S-01", "S-01"],
            "technician_id": ["T1", "T2"],
            "bay_id": ["B1", "B2"],
            "_start": [start, start],
            "_end": [end, end],
        }
    )
    with pytest.raises(AssertionError, match="slots booked twice"):
        bs.check_no_double_booking(bad, None)


def test_main_writes_workbook(tmp_path, sorted_file, capsys):
    out = tmp_path / "booked.xlsx"
    assert bs.main([str(sorted_file), "--slots", str(SLOTS), "-o", str(out)]) == 0
    sheets = pd.read_excel(out, sheet_name=None)
    assert set(sheets) == {"bookings", "next week", "slots left", "report"}
    printed = capsys.readouterr().out
    assert "Double-booking check: passed" in printed
    assert "TOTAL" in printed


def test_finds_slots_file_next_to_fault_file(tmp_path):
    pd.read_excel(ROOT / "tests" / "data" / "sample_faults.xlsx").to_csv(
        tmp_path / "faults.csv", index=False
    )
    (tmp_path / "Open Service Slots.csv").write_text(SLOTS.read_text())
    assert bs.find_slots_file(tmp_path).name == "Open Service Slots.csv"


def test_sort_overnight_skips_slots_file_in_folder(tmp_path):
    pd.read_excel(ROOT / "tests" / "data" / "sample_faults.xlsx").to_csv(
        tmp_path / "faults.csv", index=False
    )
    (tmp_path / "slots.csv").write_text(SLOTS.read_text())
    files = so.find_input_files(tmp_path)
    result = so.sort_rows(so.read_input(files, skip_other_files=True))
    assert result.total == 12
    assert result.counts["rejected"] == 1


def test_leftover_faults_are_booked_next_week(sorted_file):
    faults, slots = bs.read_faults(sorted_file), bs.read_slots(SLOTS)
    plan = bs.book_two_weeks(faults, slots)
    assert plan.next_week["fault_id"].tolist() == ["M-4", "M-7"]
    assert plan.next_week["slot_id"].str.endswith(bs.NEXT_WEEK_SUFFIX).all()
    assert (plan.next_week["status"] == "assumed").all()
    nw = plan.bookings[plan.bookings["week"] == bs.NEXT_WEEK]
    first_this_week = slots["start"].min().normalize()
    assert (pd.to_datetime(nw["slot_date"]) >= first_this_week + pd.Timedelta(days=7)).all()
    to_book = faults[faults["tag"].isin(["safety_urgent", "soon", "routine"])]
    assert set(plan.bookings["fault_id"]) == set(to_book["fault_id"])
    assert plan.bookings["slot_id"].is_unique


def test_next_week_slots_file_is_used(tmp_path, sorted_file):
    nw = pd.read_csv(SLOTS)
    nw["slot_id"] = nw["slot_id"] + "-REAL"
    nw["slot_date"] = (pd.to_datetime(nw["slot_date"]) + pd.Timedelta(days=7)).dt.strftime("%Y-%m-%d")
    path = tmp_path / "next.csv"
    nw.to_csv(path, index=False)
    plan = bs.book_two_weeks(
        bs.read_faults(sorted_file), bs.read_slots(SLOTS), bs.read_slots(path)
    )
    assert plan.next_week["slot_id"].str.endswith("-REAL").all()
