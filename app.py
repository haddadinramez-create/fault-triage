"""Morning Fault Queue: today's triaged and booked fault messages.

Run with:
    streamlit run app.py

The app reads the newest sorted_overnight*.xlsx and booked_service*.xlsx it
finds (in the repo folder, its "runs" folder, or the folder set in the
sidebar), and shows one table per urgency tag, in priority order. Rows booked
into an assumed next-week slot (slot_id ending in -NW) are highlighted so they
can be checked against the real calendar.

A fault pasted into the form is run through the triage rules and booked into
the earliest open slot of the right type that does not clash with an existing
booking for the same technician or bay. Pasted faults are saved to
queue_additions.csv next to the booked_service file; the output files
themselves are never changed.
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from book_service import BOOKING_PLAN, NEXT_WEEK, NEXT_WEEK_SUFFIX, SHARED_BAYS, THIS_WEEK  # noqa: E402
from fault_triage import triage  # noqa: E402

TITLE = "Morning Fault Queue"
SEARCH_FOLDERS = [REPO_ROOT, REPO_ROOT / "runs"]
ADDITIONS_FILE = "queue_additions.csv"

TAGS = ["safety_urgent", "soon", "routine"]
TAG_LABELS = {"safety_urgent": "Safety urgent", "soon": "Soon", "routine": "Routine"}
FIX_LABELS = {
    "tow_same_day": "Tow",
    "remote_software_fix": "Remote",
    "mobile_tech_driveway": "Mobile tech",
    "service_center_this_week": "Service center",
}
SLOT_TYPE_FOR = {(tag, fix): slot_type for tag, fix, slot_type in BOOKING_PLAN}
SLOT_COLUMNS = [
    "slot_id", "slot_date", "slot_start_time", "duration_minutes", "slot_type",
    "bay_id", "technician_id", "status", "week",
]
QUEUE_COLUMNS = [
    "message_id", "vehicle_alert_code", "message_text", "tag", "fix_path",
    "slot_id", "slot_date", "slot_start_time", "slot_type", "technician_id",
    "bay_id", "week", "source",
]


# --- Finding and loading files ------------------------------------------------


def latest_file(folders: list[Path], prefix: str) -> Path | None:
    """The most recently changed .xlsx in the folders whose name starts with prefix."""
    found = [
        p
        for folder in folders
        if folder.is_dir()
        for p in folder.glob(f"{prefix}*.xlsx")
        if not p.name.startswith("~$")
    ]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _with_times(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["slot_date"] = pd.to_datetime(df["slot_date"]).dt.strftime("%Y-%m-%d")
    df["slot_start_time"] = df["slot_start_time"].astype(str).str[:5]
    df["start"] = pd.to_datetime(df["slot_date"] + " " + df["slot_start_time"])
    df["end"] = df["start"] + pd.to_timedelta(pd.to_numeric(df["duration_minutes"]), unit="m")
    return df


def load_bookings(booked_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Bookings and the slots still open, from a book_service.py workbook."""
    sheets = pd.read_excel(booked_path, sheet_name=None, dtype=object)
    bookings = sheets["bookings"]
    if "week" not in bookings.columns:  # workbooks from before next-week booking
        bookings["week"] = THIS_WEEK
    slots_left = sheets.get("slots left", pd.DataFrame(columns=SLOT_COLUMNS))
    if "week" not in slots_left.columns:
        slots_left["week"] = THIS_WEEK
    bookings = _with_times(bookings.assign(source="overnight batch"))
    slots_left = _with_times(slots_left) if not slots_left.empty else slots_left
    return bookings, slots_left


def load_unbooked(sorted_path: Path | None, bookings: pd.DataFrame) -> pd.DataFrame:
    """Tagged faults from the sorted file that have no booking."""
    if sorted_path is None:
        return pd.DataFrame(columns=QUEUE_COLUMNS)
    tagged = pd.read_excel(sorted_path, sheet_name="sorted", dtype=object)
    if "message_id" not in tagged.columns:
        return pd.DataFrame(columns=QUEUE_COLUMNS)
    missing = tagged[~tagged["message_id"].isin(bookings["message_id"])]
    return missing.assign(source="not booked", week="not booked")


def load_additions(path: Path) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame(columns=QUEUE_COLUMNS)
    added = pd.read_csv(path, dtype=str)
    return _with_times(added) if not added.empty else added


def build_queue(bookings: pd.DataFrame, unbooked: pd.DataFrame, added: pd.DataFrame) -> pd.DataFrame:
    """All faults, ordered by tag priority, then earliest slot."""
    frames = [f for f in (bookings, added, unbooked) if not f.empty]
    queue = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=QUEUE_COLUMNS)
    for col in QUEUE_COLUMNS:
        if col not in queue.columns:
            queue[col] = None
    if "start" not in queue.columns:
        queue["start"] = pd.NaT
    queue["start"] = pd.to_datetime(queue["start"])
    queue["assumed_slot"] = queue["slot_id"].astype(str).str.endswith(NEXT_WEEK_SUFFIX)
    queue["_rank"] = queue["tag"].map({t: i for i, t in enumerate(TAGS)}).fillna(len(TAGS))
    queue = queue.sort_values(["_rank", "start", "message_id"], na_position="last", kind="stable")
    return queue.drop(columns="_rank").reset_index(drop=True)


# --- Booking a pasted fault ----------------------------------------------------


def _busy(queue: pd.DataFrame, key: str, who) -> list[tuple]:
    rows = queue[(queue[key] == who) & queue["start"].notna()]
    return list(zip(rows["start"], rows["end"]))


def next_free_slot(slot_type: str, slots_left: pd.DataFrame, queue: pd.DataFrame) -> pd.Series | None:
    """Earliest open slot of the type, unused and with no technician or bay clash."""
    if slots_left.empty:
        return None
    taken = set(queue["slot_id"].dropna().astype(str))
    candidates = slots_left[
        (slots_left["slot_type"] == slot_type) & ~slots_left["slot_id"].astype(str).isin(taken)
    ].sort_values(["start", "slot_id"])
    if "end" not in queue.columns:
        queue = queue.assign(end=pd.NaT)
    for _, slot in candidates.iterrows():
        tech, bay = slot.get("technician_id"), slot.get("bay_id")
        clash = pd.notna(tech) and any(
            slot["start"] < e and s < slot["end"] for s, e in _busy(queue, "technician_id", tech)
        )
        if not clash and pd.notna(bay) and bay not in SHARED_BAYS:
            clash = any(slot["start"] < e and s < slot["end"] for s, e in _busy(queue, "bay_id", bay))
        if not clash:
            return slot
    return None


def triage_and_book(
    message_id: str, code: str, text: str, slots_left: pd.DataFrame, queue: pd.DataFrame
) -> dict:
    """Triage one pasted fault and book it. Raises ValueError on bad input."""
    message_id = message_id.strip()
    if not message_id:
        raise ValueError("message_id is required")
    if message_id in set(queue["message_id"].astype(str)):
        raise ValueError(f"{message_id} is already in the queue")
    record = triage(code, text, message_id)  # raises a ValidationError on blank text
    tag, fix = record.tag.value, record.fix_path.value
    row = {
        "message_id": message_id,
        "vehicle_alert_code": record.vehicle_alert_code,
        "message_text": record.message_text,
        "tag": tag,
        "fix_path": fix,
        "source": "pasted " + datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    slot = next_free_slot(SLOT_TYPE_FOR[(tag, fix)], slots_left, queue)
    if slot is None:
        return {**row, "week": "not booked"}
    return {
        **row,
        **{c: slot.get(c) for c in SLOT_COLUMNS if c != "status"},
        "duration_minutes": slot.get("duration_minutes"),
    }


def save_addition(path: Path, row: dict) -> None:
    added = pd.read_csv(path, dtype=str) if path.is_file() else pd.DataFrame()
    added = pd.concat([added, pd.DataFrame([row])], ignore_index=True)
    added.to_csv(path, index=False)


# --- Filtering -----------------------------------------------------------------


def apply_filters(
    queue: pd.DataFrame, tags: list[str], fixes: list[str], dates: tuple[date, date] | None
) -> pd.DataFrame:
    out = queue[queue["tag"].isin(tags) & queue["fix_path"].isin(fixes)]
    if dates:
        start, end = dates
        day = out["start"].dt.date
        out = out[day.isna() | ((day >= start) & (day <= end))]
    return out


def summary_counts(queue: pd.DataFrame) -> dict[str, int]:
    return {
        "this_week": int((queue["week"] == THIS_WEEK).sum()),
        "next_week": int((queue["week"] == NEXT_WEEK).sum()),
        "assumed": int(queue["assumed_slot"].sum()),
        "not_booked": int(queue["slot_id"].isna().sum()),
    }


# --- Page ----------------------------------------------------------------------


def _table(df: pd.DataFrame):
    view = df.assign(
        fix_path=df["fix_path"].map(FIX_LABELS).fillna(df["fix_path"]),
        slot=df["slot_id"].fillna("not booked"),
        date=df["slot_date"].fillna(""),
        time=df["slot_start_time"].fillna(""),
    )[["message_id", "vehicle_alert_code", "message_text", "fix_path", "slot", "date", "time", "week"]]
    assumed = df["assumed_slot"].tolist()

    def highlight(row):
        style = "background-color: #fff3cd; color: #664d03" if assumed[row.name] else ""
        return [style] * len(row)

    return view.reset_index(drop=True).style.apply(highlight, axis=1)


def main() -> None:
    import streamlit as st

    st.set_page_config(page_title=TITLE, layout="wide")
    st.title(TITLE)

    with st.sidebar:
        st.header("Files")
        folder_text = st.text_input("Folder with the output files (optional)", "")
        folders = [Path(folder_text).expanduser()] if folder_text else SEARCH_FOLDERS
        sorted_path = latest_file(folders, "sorted_overnight")
        booked_path = latest_file(folders, "booked_service")
        st.caption(f"Sorted: {sorted_path.name if sorted_path else 'not found'}")
        st.caption(f"Booked: {booked_path.name if booked_path else 'not found'}")

    if booked_path is None:
        st.error(
            "No booked_service*.xlsx found. Run scripts/sort_overnight.py and "
            "scripts/book_service.py, or set the folder in the sidebar."
        )
        return

    additions_path = booked_path.parent / ADDITIONS_FILE
    bookings, slots_left = load_bookings(booked_path)
    added = load_additions(additions_path)
    queue = build_queue(bookings, load_unbooked(sorted_path, bookings), added)

    counts = summary_counts(queue)
    cols = st.columns(4)
    cols[0].metric("Booked this week", counts["this_week"])
    cols[1].metric("Booked next week", counts["next_week"])
    cols[2].metric("Assumed -NW slots to verify", counts["assumed"])
    cols[3].metric("Not booked", counts["not_booked"])
    if counts["assumed"]:
        st.warning(
            f"{counts['assumed']} faults are in assumed next-week slots (slot_id ends in "
            f"{NEXT_WEEK_SUFFIX}). They are highlighted below: check them against the real "
            "calendar before the day starts."
        )

    with st.sidebar:
        st.header("Filters")
        tags = st.multiselect("Tag", TAGS, default=TAGS, format_func=TAG_LABELS.get)
        fixes = st.multiselect(
            "Fix path", list(FIX_LABELS), default=list(FIX_LABELS), format_func=FIX_LABELS.get
        )
        days = queue["start"].dropna().dt.date
        dates = None
        if not days.empty:
            picked = st.date_input(
                "Slot date", (days.min(), days.max()), min_value=days.min(), max_value=days.max()
            )
            if isinstance(picked, (tuple, list)) and len(picked) == 2:
                dates = (picked[0], picked[1])

    shown = apply_filters(queue, tags, fixes, dates)
    for tag in TAGS:
        if tag not in tags:
            continue
        part = shown[shown["tag"] == tag]
        st.subheader(f"{TAG_LABELS[tag]} ({len(part)})")
        if part.empty:
            st.caption("Nothing matches the filters.")
        else:
            st.dataframe(_table(part), hide_index=True, width="stretch")

    st.divider()
    st.subheader("Add a fault message")
    note = st.session_state.pop("added_note", None)
    if note:
        getattr(st, note[0])(note[1])
    with st.form("add_fault", clear_on_submit=True):
        c1, c2 = st.columns(2)
        message_id = c1.text_input("message_id")
        code = c2.text_input("vehicle_alert_code", placeholder="NONE")
        text = st.text_area("message_text")
        submitted = st.form_submit_button("Triage and book")
    if submitted:
        try:
            row = triage_and_book(message_id, code, text, slots_left, queue)
        except Exception as err:  # noqa: BLE001 - show any bad input to the user
            st.error(f"Could not add the fault: {err}")
        else:
            save_addition(additions_path, row)
            label = TAG_LABELS[row["tag"]]
            if row.get("slot_id"):
                st.session_state["added_note"] = (
                    "success",
                    f"{row['message_id']}: {label}, {FIX_LABELS[row['fix_path']]}. Booked "
                    f"{row['slot_id']} on {row['slot_date']} at {row['slot_start_time']}.",
                )
            else:
                st.session_state["added_note"] = (
                    "warning",
                    f"{row['message_id']}: {label}, but no open slot of the right type is left.",
                )
            st.rerun()


if __name__ == "__main__":
    main()
