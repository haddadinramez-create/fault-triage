"""Sort every fault message in an Excel file with the triage rules.

Usage:
    python scripts/sort_overnight.py [INPUT] [-o OUTPUT]

INPUT is an Excel (.xlsx, .xlsm, .xls) or CSV file, or a folder of them. The
format is read from the file's content, so a missing or hidden extension is
fine. With no INPUT, the script reads every such file in the "Input file"
folder at the repo root. Each file's
first sheet is read, and it needs a vehicle_alert_code and a message_text
column (header case and spaces do not matter).

Every row is processed, and a bad row never stops the run. The output workbook
(sorted_overnight.xlsx by default) has three sheets:

    sorted      original columns plus tag and fix_path, safety urgent first,
                then soon, then routine
    no action   rows that match no rule
    rejected    rows that failed validation, with row number and reason
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from fault_triage import UrgencyTag, triage  # noqa: E402

DEFAULT_INPUT = REPO_ROOT / "Input file"
DEFAULT_OUTPUT = Path("sorted_overnight.xlsx")
REQUIRED_COLUMNS = ("vehicle_alert_code", "message_text")
HAND_CHECK_COLUMN = "hand_checked_safety_fault"
TRUE_VALUES = {"true", "yes", "y", "1", "x"}
TAG_ORDER = {tag.value: i for i, tag in enumerate(UrgencyTag)}

log = logging.getLogger("sort_overnight")


@dataclass
class Result:
    sorted: pd.DataFrame
    no_action: pd.DataFrame
    rejected: pd.DataFrame
    total: int
    counts: dict[str, int] = field(default_factory=dict)
    # Rows the hand_checked_safety_fault column marks TRUE that the rules did
    # not tag safety urgent. None when the input has no such column.
    missed_safety: pd.DataFrame | None = None


def _normalize(name: object) -> str:
    return str(name).strip().lower().replace(" ", "_")


def _cell(value: object) -> str | None:
    """Turn an Excel cell into a string, or None when it is blank."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text or None


def _reason(err: Exception) -> str:
    if isinstance(err, ValidationError):
        parts = []
        for e in err.errors():
            where = ".".join(str(p) for p in e["loc"]) or "record"
            blank = e.get("input") is None or e["type"] == "string_too_short"
            parts.append(f"{where}: {'missing or blank' if blank else e['msg']}")
        return "; ".join(parts)
    return f"{type(err).__name__}: {err}"


EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls"}
CSV_SUFFIXES = {".csv", ".txt"}
ZIP_MAGIC = b"PK\x03\x04"  # .xlsx / .xlsm
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old .xls


def file_format(path: Path) -> str | None:
    """Return "xlsx", "xls" or "csv" from the file's content and name.

    Works when Windows hides the extension, the extension is in capitals, or
    there is no extension at all.
    """
    try:
        with path.open("rb") as f:
            head = f.read(8)
    except OSError:
        return None
    if head.startswith(ZIP_MAGIC):
        return "xlsx"
    if head.startswith(OLE_MAGIC):
        return "xls"
    if path.suffix.lower() in CSV_SUFFIXES:
        return "csv"
    return None


def _skip(p: Path) -> bool:
    name = p.name.lower()
    return (
        not p.is_file()
        or name.startswith(("~$", "."))
        or name == "desktop.ini"
        or name == DEFAULT_OUTPUT.name.lower()
    )


def find_input_files(path: Path) -> list[Path]:
    """Return the Excel or CSV files to read from a file or a folder."""
    if path.is_file():
        if file_format(path) is None:
            raise FileNotFoundError(f"Not an Excel or CSV file: {path}")
        return [path]
    if path.is_dir():
        seen = sorted(p for p in path.iterdir() if p.is_file())
        files = [p for p in seen if not _skip(p) and file_format(p)]
        if files:
            return files
        listing = ", ".join(repr(p.name) for p in seen) or "(empty folder)"
        raise FileNotFoundError(
            f"No Excel (.xlsx, .xlsm, .xls) or CSV files in {path}. Files seen: {listing}"
        )
    raise FileNotFoundError(f"Input not found: {path}")


def _read_one(path: Path) -> pd.DataFrame:
    fmt = file_format(path)
    if fmt == "csv":
        return pd.read_csv(path, dtype=object, encoding="utf-8-sig")
    engine = "xlrd" if fmt == "xls" else "openpyxl"
    return pd.read_excel(path, sheet_name=0, dtype=object, engine=engine)


def read_input(paths: list[Path], skip_other_files: bool = False) -> pd.DataFrame:
    """Read the first sheet of each file as text, adding source and row number.

    A file that cannot be read is logged and skipped. With skip_other_files,
    a file without the fault columns (such as a service slots list in the
    same folder) is skipped too.
    """
    frames = []
    for path in paths:
        try:
            df = _read_one(path)
        except Exception as err:  # noqa: BLE001 - one bad file must not stop the run
            log.error("Could not read %s: %s", path.name, err)
            continue
        if skip_other_files:
            cols = {_normalize(c) for c in df.columns}
            if not set(REQUIRED_COLUMNS) <= cols:
                log.info("Skipping %s: not a fault message file", path.name)
                continue
        log.info("Read %d rows from %s", len(df), path.name)
        df.insert(0, "excel_row", range(2, len(df) + 2))  # row 1 is the header
        df.insert(0, "source_file", path.name)
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["source_file", "excel_row"]
    )


def sort_rows(df: pd.DataFrame) -> Result:
    """Triage every row. Never raises for a bad row."""
    columns = {_normalize(c): c for c in df.columns}
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    original = [c for c in df.columns if c not in ("source_file", "excel_row")]

    kept, no_action, rejected = [], [], []
    for _, row in df.iterrows():
        base = row.to_dict()
        where = f"{row['source_file']} row {row['excel_row']}"
        try:
            if missing:
                raise ValueError(f"missing column(s): {', '.join(missing)}")
            code = _cell(row[columns["vehicle_alert_code"]])
            text = _cell(row[columns["message_text"]])
            msg_id = _cell(row[columns["message_id"]]) if "message_id" in columns else None
            record = triage(code, text, msg_id)
        except Exception as err:  # noqa: BLE001 - a bad row must never stop the run
            reason = _reason(err)
            log.warning("Rejected %s: %s", where, reason)
            rejected.append({**base, "reason": reason})
            continue
        if record is None:
            no_action.append(base)
        else:
            kept.append(
                {**base, "tag": record.tag.value, "fix_path": record.fix_path.value}
            )

    lead = ["source_file", "excel_row"]
    sorted_df = pd.DataFrame(kept, columns=lead + original + ["tag", "fix_path"])
    if not sorted_df.empty:
        sorted_df = sorted_df.sort_values(
            "tag", key=lambda s: s.map(TAG_ORDER), kind="stable"
        ).reset_index(drop=True)

    counts = {tag.value: int((sorted_df["tag"] == tag.value).sum()) for tag in UrgencyTag}
    counts["no_action"] = len(no_action)
    counts["rejected"] = len(rejected)
    total = len(df)
    if sum(counts.values()) != total:
        raise AssertionError(f"Counts {counts} do not add up to {total} rows")

    result = Result(
        sorted=sorted_df,
        no_action=pd.DataFrame(no_action, columns=lead + original),
        rejected=pd.DataFrame(rejected, columns=lead + original + ["reason"]),
        total=total,
        counts=counts,
    )
    if HAND_CHECK_COLUMN in columns:
        result.missed_safety = _missed_safety(
            result, columns[HAND_CHECK_COLUMN], columns.get("message_text")
        )
    return result


def _is_true(value: object) -> bool:
    if isinstance(value, bool):
        return value
    text = _cell(value)
    return text is not None and text.lower() in TRUE_VALUES


def _missed_safety(result: Result, column: str, text_col: str | None) -> pd.DataFrame:
    """Hand-checked safety rows that did not end up safety urgent."""
    others = [
        result.sorted[result.sorted["tag"] != UrgencyTag.SAFETY_URGENT.value].assign(
            sheet="sorted"
        ),
        result.no_action.assign(sheet="no action"),
        result.rejected.assign(sheet="rejected"),
    ]
    rows = pd.concat([o for o in others if not o.empty], ignore_index=True) if any(
        not o.empty for o in others
    ) else pd.DataFrame(columns=[column])
    missed = rows[rows[column].map(_is_true)] if not rows.empty else rows
    for _, r in missed.iterrows():
        log.warning(
            "Hand-checked safety fault not tagged safety urgent: %s row %s (%s): %r",
            r["source_file"], r["excel_row"], r["sheet"], r.get(text_col),
        )
    return missed.reset_index(drop=True)


def write_output(result: Result, path: Path) -> None:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        result.sorted.to_excel(writer, sheet_name="sorted", index=False)
        result.no_action.to_excel(writer, sheet_name="no action", index=False)
        result.rejected.to_excel(writer, sheet_name="rejected", index=False)
        if result.missed_safety is not None and not result.missed_safety.empty:
            result.missed_safety.to_excel(
                writer, sheet_name="missed safety", index=False
            )


def summary(result: Result) -> str:
    c = result.counts
    return "\n".join(
        [
            f"Total rows:     {result.total}",
            f"Safety urgent:  {c['safety_urgent']}",
            f"Soon:           {c['soon']}",
            f"Routine:        {c['routine']}",
            f"No action:      {c['no_action']}",
            f"Rejected:       {c['rejected']}",
        ]
        + (
            []
            if result.missed_safety is None
            else [
                "Hand-checked safety faults not tagged safety urgent: "
                f"{len(result.missed_safety)}"
            ]
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=DEFAULT_INPUT,
        help='an Excel or CSV file, or a folder of them (default: "Input file" at the repo root)',
    )
    parser.add_argument(
        "-o", "--output", type=Path, default=DEFAULT_OUTPUT,
        help="output workbook (default: sorted_overnight.xlsx)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        files = find_input_files(args.input)
    except FileNotFoundError as err:
        log.error("%s", err)
        return 2

    result = sort_rows(read_input(files, skip_other_files=args.input.is_dir()))
    write_output(result, args.output)
    print(f"Wrote {args.output}")
    print(summary(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
