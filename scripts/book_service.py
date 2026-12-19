"""Book sorted faults into open service slots for the week.

Usage:
    python scripts/book_service.py [SORTED] [--slots SLOTS] [-o OUTPUT]

SORTED is the workbook from sort_overnight.py (default sorted_overnight.xlsx);
its "sorted" sheet is read. SLOTS is the open service slots file (.csv or
Excel). With no --slots, the script uses the file in the "Input file" folder
that has slot_id and slot_type columns.

Booking rules:

1. Safety urgent faults are booked first, into service_center_bay slots.
2. Soon faults get the service_center_bay slots that are left.
3. Routine faults with remote_software_fix go into remote_ota_or_diagnostic
   slots, and those with mobile_tech_driveway go into mobile_service_visit
   slots.

Within each group, the earliest received fault gets the earliest open slot. A
slot is never used twice, and a technician or a physical bay is never booked
into two slots that overlap.

Faults that find no slot this week are booked into next week, so every fault
with a fix path gets a slot. Next week's slots come from --next-week-slots
when given. Otherwise they are this week's open slots copied 7 days later,
with "-NW" added to each slot_id and status "assumed"; check those against
the real calendar once it is out.

The output workbook (booked_service.xlsx by default) has four sheets:
bookings (with a week column), next week (the faults booked into next week),
slots left, and report.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

from sort_overnight import DEFAULT_INPUT, _read_one, _skip, file_format  # noqa: E402

DEFAULT_SORTED = Path("sorted_overnight.xlsx")
DEFAULT_OUTPUT = Path("booked_service.xlsx")
SLOT_COLUMNS = ("slot_id", "slot_date", "slot_start_time", "duration_minutes", "slot_type")

# Booking order and the slot type each fix path goes into.
BOOKING_PLAN = [
    ("safety_urgent", "tow_same_day", "service_center_bay"),
    ("soon", "service_center_this_week", "service_center_bay"),
    ("routine", "remote_software_fix", "remote_ota_or_diagnostic"),
    ("routine", "mobile_tech_driveway", "mobile_service_visit"),
]
THIS_WEEK = "this week"
NEXT_WEEK = "next week"
NEXT_WEEK_SUFFIX = "-NW"

# Bays that several technicians share at the same time, so overlaps are fine.
SHARED_BAYS = {"REMOTE-DESK"}

log = logging.getLogger("book_service")


@dataclass
class Plan:
    bookings: pd.DataFrame
    next_week: pd.DataFrame
    slots_left: pd.DataFrame
    report: pd.DataFrame


# --- Reading ----------------------------------------------------------------


def find_slots_file(folder: Path) -> Path:
    """Return the file in the folder that looks like a service slots list."""
    if not folder.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder}")
    seen = []
    for path in sorted(folder.iterdir()):
        if _skip(path) or not file_format(path):
            continue
        seen.append(path.name)
        try:
            cols = {str(c).strip().lower() for c in _read_one(path).columns}
        except Exception:  # noqa: BLE001
            continue
        if {"slot_id", "slot_type"} <= cols:
            return path
    raise FileNotFoundError(
        f"No slots file (with slot_id and slot_type columns) in {folder}. "
        f"Files seen: {', '.join(seen) or '(none)'}"
    )


def read_slots(path: Path) -> pd.DataFrame:
    slots = _read_one(path)
    slots.columns = [str(c).strip().lower() for c in slots.columns]
    missing = [c for c in SLOT_COLUMNS if c not in slots.columns]
    if missing:
        raise ValueError(f"Slots file is missing column(s): {', '.join(missing)}")
    if "status" in slots.columns:
        closed = slots["status"].astype(str).str.strip().str.lower() != "open"
        if closed.any():
            log.info("Skipping %d slots that are not open", int(closed.sum()))
        slots = slots[~closed]
    slots = slots.copy()
    slots["slot_type"] = slots["slot_type"].astype(str).str.strip()
    slots["start"] = pd.to_datetime(
        slots["slot_date"].astype(str).str[:10] + " " + slots["slot_start_time"].astype(str)
    )
    slots["end"] = slots["start"] + pd.to_timedelta(
        pd.to_numeric(slots["duration_minutes"]), unit="m"
    )
    if not slots["slot_id"].is_unique:
        dupes = slots.loc[slots["slot_id"].duplicated(), "slot_id"].tolist()
        raise ValueError(f"Slots file lists these slot_ids more than once: {dupes}")
    return slots.sort_values(["start", "slot_id"]).reset_index(drop=True)


def read_faults(path: Path) -> pd.DataFrame:
    faults = pd.read_excel(path, sheet_name="sorted", dtype=object)
    for col in ("tag", "fix_path"):
        if col not in faults.columns:
            raise ValueError(f"{path} has no {col} column; run sort_overnight.py first")
    if "message_id" in faults.columns:
        faults["fault_id"] = faults["message_id"].astype(str)
    else:
        faults["fault_id"] = (
            faults["source_file"].astype(str) + " row " + faults["excel_row"].astype(str)
        )
    if "received_at" in faults.columns:
        faults["received"] = pd.to_datetime(faults["received_at"], errors="coerce")
    else:
        faults["received"] = pd.NaT
    return faults


# --- Booking ----------------------------------------------------------------


def _overlaps(busy: list[tuple], start, end) -> bool:
    return any(start < b_end and b_start < end for b_start, b_end in busy)


def book(faults: pd.DataFrame, slots: pd.DataFrame) -> Plan:
    used: set[str] = set()
    tech_busy: dict[str, list] = {}
    bay_busy: dict[str, list] = {}
    bookings, next_week = [], []

    for tag, fix_path, slot_type in BOOKING_PLAN:
        group = faults[(faults["tag"] == tag) & (faults["fix_path"] == fix_path)]
        group = group.assign(_order=range(len(group))).sort_values(
            ["received", "_order"], na_position="last", kind="stable"
        )
        candidates = slots[slots["slot_type"] == slot_type]
        for _, fault in group.iterrows():
            chosen = None
            for _, slot in candidates.iterrows():
                if slot["slot_id"] in used:
                    continue
                if pd.notna(fault["received"]) and slot["start"] < fault["received"]:
                    continue
                tech = slot.get("technician_id")
                bay = slot.get("bay_id")
                if pd.notna(tech) and _overlaps(tech_busy.get(tech, []), slot["start"], slot["end"]):
                    continue
                if (
                    pd.notna(bay)
                    and bay not in SHARED_BAYS
                    and _overlaps(bay_busy.get(bay, []), slot["start"], slot["end"])
                ):
                    continue
                chosen = slot
                break
            base = fault.drop(labels=["received", "_order"]).to_dict()
            if chosen is None:
                next_week.append({**base, "needed_slot_type": slot_type})
                continue
            used.add(chosen["slot_id"])
            if pd.notna(chosen.get("technician_id")):
                tech_busy.setdefault(chosen["technician_id"], []).append(
                    (chosen["start"], chosen["end"])
                )
            if pd.notna(chosen.get("bay_id")):
                bay_busy.setdefault(chosen["bay_id"], []).append(
                    (chosen["start"], chosen["end"])
                )
            slot_info = chosen.drop(labels=["start", "end"]).to_dict()
            bookings.append({**base, **slot_info, "_start": chosen["start"], "_end": chosen["end"]})

    bookings_df = pd.DataFrame(bookings)
    next_df = pd.DataFrame(next_week)
    slots_left = slots[~slots["slot_id"].isin(used)].drop(columns=["start", "end"])

    check_no_double_booking(bookings_df, faults)
    if len(bookings_df) + len(next_df) != sum(
        ((faults["tag"] == t) & (faults["fix_path"] == f)).sum() for t, f, _ in BOOKING_PLAN
    ):
        raise AssertionError("Booked plus next week does not equal the faults to book")

    report = build_report(bookings_df, next_df, slots, slots_left)
    if not bookings_df.empty:
        bookings_df = bookings_df.drop(columns=["_start", "_end"])
    return Plan(bookings_df, next_df, slots_left.reset_index(drop=True), report)


def check_no_double_booking(bookings: pd.DataFrame, faults: pd.DataFrame) -> None:
    """Raise if a slot, a fault, a technician or a physical bay is booked twice."""
    if bookings.empty:
        return
    problems = []
    dup_slots = bookings.loc[bookings["slot_id"].duplicated(), "slot_id"].tolist()
    if dup_slots:
        problems.append(f"slots booked twice: {dup_slots}")
    dup_faults = bookings.loc[bookings["fault_id"].duplicated(), "fault_id"].tolist()
    if dup_faults:
        problems.append(f"faults booked twice: {dup_faults}")
    for key in ("technician_id", "bay_id"):
        if key not in bookings.columns:
            continue
        for who, g in bookings.groupby(key):
            if key == "bay_id" and who in SHARED_BAYS:
                continue
            g = g.sort_values("_start")
            clash = g["_start"].iloc[1:].values < g["_end"].iloc[:-1].values
            if clash.any():
                problems.append(f"{key} {who} has overlapping bookings")
    if problems:
        raise AssertionError("Double booking found: " + "; ".join(problems))
    log.info("Check passed: no slot, fault, technician or bay is double booked")


def build_report(bookings, next_week, slots, slots_left) -> pd.DataFrame:
    rows = []
    for tag, fix_path, slot_type in BOOKING_PLAN:
        def count(df):
            if df.empty:
                return 0
            return int(((df["tag"] == tag) & (df["fix_path"] == fix_path)).sum())

        booked, rolled = count(bookings), count(next_week)
        rows.append(
            {
                "tag": tag,
                "fix_path": fix_path,
                "slot_type": slot_type,
                "faults": booked + rolled,
                "booked_this_week": booked,
                "next_week": rolled,
            }
        )
    report = pd.DataFrame(rows)
    total = {k: int(report[k].sum()) for k in ("faults", "booked_this_week", "next_week")}
    report = pd.concat(
        [report, pd.DataFrame([{"tag": "TOTAL", "fix_path": "", "slot_type": "", **total}])],
        ignore_index=True,
    )

    open_by_type = slots.groupby("slot_type").size()
    left_by_type = slots_left.groupby("slot_type").size()
    slot_rows = pd.DataFrame(
        {
            "slot_type": open_by_type.index,
            "open_slots": open_by_type.values,
            "slots_left": [int(left_by_type.get(t, 0)) for t in open_by_type.index],
        }
    )
    slot_rows["slots_booked"] = slot_rows["open_slots"] - slot_rows["slots_left"]
    report.attrs["slots"] = slot_rows
    return report


def copy_to_next_week(slots: pd.DataFrame) -> pd.DataFrame:
    """This week's open slots, 7 days later, as assumed next-week slots."""
    shift = pd.Timedelta(days=7)
    nw = slots.copy()
    nw["slot_id"] = nw["slot_id"].astype(str) + NEXT_WEEK_SUFFIX
    nw["start"] = nw["start"] + shift
    nw["end"] = nw["end"] + shift
    nw["slot_date"] = nw["start"].dt.strftime("%Y-%m-%d")
    nw["status"] = "assumed"
    return nw


def book_two_weeks(
    faults: pd.DataFrame, slots: pd.DataFrame, next_slots: pd.DataFrame | None = None
) -> Plan:
    """Book this week first, then book every leftover fault into next week."""
    first = book(faults, slots)
    bookings = first.bookings.assign(week=THIS_WEEK)
    slots_left = first.slots_left.assign(week=THIS_WEEK)
    next_booked = first.next_week.iloc[0:0]
    if not first.next_week.empty:
        if next_slots is None:
            next_slots = copy_to_next_week(slots)
        leftover = faults[faults["fault_id"].isin(first.next_week["fault_id"])]
        second = book(leftover, next_slots)
        if not second.next_week.empty:
            ids = second.next_week["fault_id"].tolist()
            raise RuntimeError(f"Not enough slots next week either for: {ids}")
        next_booked = second.bookings.assign(week=NEXT_WEEK)
        bookings = pd.concat([bookings, next_booked], ignore_index=True)
        slots_left = pd.concat(
            [slots_left, second.slots_left.assign(week=NEXT_WEEK)], ignore_index=True
        )
    to_book = {
        fid
        for t, f, _ in BOOKING_PLAN
        for fid in faults.loc[(faults["tag"] == t) & (faults["fix_path"] == f), "fault_id"]
    }
    booked = set(bookings["fault_id"]) if not bookings.empty else set()
    if to_book - booked:
        raise AssertionError(f"Faults left unbooked: {sorted(to_book - booked)}")
    report = first.report
    report = report.rename(columns={"next_week": "booked_next_week"})
    report.attrs = first.report.attrs
    return Plan(bookings, next_booked.reset_index(drop=True), slots_left, report)


# --- Output -----------------------------------------------------------------


def write_output(plan: Plan, path: Path) -> None:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        plan.bookings.to_excel(writer, sheet_name="bookings", index=False)
        plan.next_week.to_excel(writer, sheet_name="next week", index=False)
        plan.slots_left.to_excel(writer, sheet_name="slots left", index=False)
        plan.report.to_excel(writer, sheet_name="report", index=False)
        plan.report.attrs["slots"].to_excel(
            writer, sheet_name="report", index=False, startrow=len(plan.report) + 2
        )


def summary(plan: Plan) -> str:
    lines = ["Booked this week / booked next week, by fault type:"]
    for _, r in plan.report.iterrows():
        label = r["tag"] if r["tag"] == "TOTAL" else f"{r['tag']} ({r['fix_path']})"
        lines.append(
            f"  {label:<45} {r['booked_this_week']:>4} this week  "
            f"{r['booked_next_week']:>4} next week"
        )
    lines.append("Slots by type (booked / open, left):")
    for _, r in plan.report.attrs["slots"].iterrows():
        lines.append(
            f"  {r['slot_type']:<45} {r['slots_booked']:>4} / {r['open_slots']:<4} {r['slots_left']:>4} left"
        )
    lines.append("Double-booking check: passed")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("sorted", nargs="?", type=Path, default=DEFAULT_SORTED,
                        help="output of sort_overnight.py (default: sorted_overnight.xlsx)")
    parser.add_argument("--slots", type=Path, default=None,
                        help='open service slots file (default: found in "Input file")')
    parser.add_argument("--next-week-slots", type=Path, default=None,
                        help="next week's open slots (default: this week's copied 7 days later)")
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT,
                        help="output workbook (default: booked_service.xlsx)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        slots_path = args.slots or find_slots_file(DEFAULT_INPUT)
        if not args.sorted.is_file():
            raise FileNotFoundError(f"Sorted faults file not found: {args.sorted}")
        faults = read_faults(args.sorted)
        slots = read_slots(slots_path)
        next_slots = read_slots(args.next_week_slots) if args.next_week_slots else None
    except (FileNotFoundError, ValueError) as err:
        log.error("%s", err)
        return 2

    log.info("Booking %d faults into %d open slots from %s", len(faults), len(slots), slots_path.name)
    plan = book_two_weeks(faults, slots, next_slots)
    if not plan.next_week.empty and next_slots is None:
        log.warning(
            "%d faults booked into next week using this week's slots copied 7 days "
            "later (slot_id ends in %s); check them against next week's calendar",
            len(plan.next_week), NEXT_WEEK_SUFFIX,
        )
    write_output(plan, args.output)
    print(f"Wrote {args.output}")
    print(summary(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
