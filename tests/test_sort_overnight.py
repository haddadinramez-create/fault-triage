import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "data" / "sample_faults.xlsx"

spec = importlib.util.spec_from_file_location(
    "sort_overnight", ROOT / "scripts" / "sort_overnight.py"
)
so = importlib.util.module_from_spec(spec)
sys.modules["sort_overnight"] = so
spec.loader.exec_module(so)


@pytest.fixture
def output(tmp_path, capsys):
    out = tmp_path / "sorted_overnight.xlsx"
    assert so.main([str(SAMPLE), "-o", str(out)]) == 0
    return out, capsys.readouterr().out


def test_all_rows_are_accounted_for(output):
    out, printed = output
    sheets = pd.read_excel(out, sheet_name=None)
    assert set(sheets) == {"sorted", "no action", "rejected"}
    assert sum(len(df) for df in sheets.values()) == 12
    assert "Total rows:     12" in printed


def test_summary_counts(output):
    _, printed = output
    for line in [
        "Safety urgent:  4",
        "Soon:           2",
        "Routine:        5",
        "No action:      0",
        "Rejected:       1",
    ]:
        assert line in printed


def test_sorted_sheet_keeps_columns_and_order(output):
    out, _ = output
    df = pd.read_excel(out, sheet_name="sorted")
    for col in ["VIN", "Vehicle Alert Code", "message_text", "tag", "fix_path"]:
        assert col in df.columns
    order = {"safety_urgent": 0, "soon": 1, "routine": 2}
    ranks = df["tag"].map(order).tolist()
    assert ranks == sorted(ranks)
    by_vin = df.set_index("VIN")
    assert by_vin.loc["VIN006", "tag"] == "safety_urgent"  # braking wording
    assert by_vin.loc["VIN008", "fix_path"] == "tow_same_day"  # no code, steering
    assert by_vin.loc["VIN009", "tag"] == "soon"  # range drop wording
    assert by_vin.loc["VIN004", "fix_path"] == "remote_software_fix"
    assert by_vin.loc["VIN012", "fix_path"] == "mobile_tech_driveway"


def test_rejected_sheet_has_row_number_and_reason(output):
    out, _ = output
    rej = pd.read_excel(out, sheet_name="rejected")
    assert rej["VIN"].tolist() == ["VIN007"]
    assert rej["excel_row"].tolist() == [8]
    assert rej["reason"][0] == "message_text: missing or blank"


def test_no_code_rows_are_routine_not_no_action(output):
    out, _ = output
    assert pd.read_excel(out, sheet_name="no action").empty
    by_vin = pd.read_excel(out, sheet_name="sorted").set_index("VIN")
    assert by_vin.loc[["VIN005", "VIN011"], "tag"].tolist() == ["routine", "routine"]


def test_missing_column_rejects_every_row_without_stopping(tmp_path):
    src = tmp_path / "bad.xlsx"
    pd.DataFrame({"code": ["ABS_w002", "HVAC_w003"]}).to_excel(src, index=False)
    result = so.sort_rows(so.read_input([src]))
    assert result.counts["rejected"] == 2 == result.total
    assert "missing column" in result.rejected["reason"][0]


def test_folder_input_reads_every_xlsx(tmp_path):
    for name in ["a.xlsx", "b.xlsx"]:
        pd.read_excel(SAMPLE).to_excel(tmp_path / name, index=False)
    (tmp_path / "~$a.xlsx").write_text("lock file")
    files = so.find_input_files(tmp_path)
    assert [f.name for f in files] == ["a.xlsx", "b.xlsx"]
    assert so.sort_rows(so.read_input(files)).total == 24


def test_missing_input_returns_error(tmp_path):
    assert so.main([str(tmp_path / "nope.xlsx")]) == 2


def test_finds_excel_without_extension_and_other_formats(tmp_path):
    src = pd.read_excel(SAMPLE)
    src.to_excel(tmp_path / "Overnight Fault Message Batch (16 November 2026)", index=False, engine="openpyxl")
    src.to_excel(tmp_path / "upper.XLSM", index=False, engine="openpyxl")
    src.to_csv(tmp_path / "batch.csv", index=False)
    (tmp_path / "notes.docx.tmp").write_text("not a sheet")
    files = so.find_input_files(tmp_path)
    assert sorted(f.name for f in files) == [
        "Overnight Fault Message Batch (16 November 2026)",
        "batch.csv",
        "upper.XLSM",
    ]
    result = so.sort_rows(so.read_input(files))
    assert result.total == 36
    assert result.counts["safety_urgent"] == 12


def test_old_xls_is_detected(tmp_path):
    xls = tmp_path / "old.xls"
    xls.write_bytes(so.OLE_MAGIC + b"\0" * 100)
    assert so.file_format(xls) == "xls"


def test_error_lists_files_seen(tmp_path):
    (tmp_path / "readme.pdf").write_text("x")
    with pytest.raises(FileNotFoundError, match="readme.pdf"):
        so.find_input_files(tmp_path)


def test_unreadable_file_is_skipped(tmp_path):
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(so.ZIP_MAGIC + b"garbage")
    good = tmp_path / "good.xlsx"
    pd.read_excel(SAMPLE).to_excel(good, index=False)
    result = so.sort_rows(so.read_input([bad, good]))
    assert result.total == 12


def test_hand_checked_safety_rows_are_compared(tmp_path, capsys):
    src = tmp_path / "batch.xlsx"
    pd.DataFrame(
        {
            "vehicle_alert_code": ["NONE", "NONE", "NONE", "HVAC_w003"],
            "message_text": [
                "pedal feels soft this evening",
                "tugs to the left when stopping",
                "Seat feels wobbly",
                "Cabin fan noisy",
            ],
            "hand_checked_safety_fault": [True, "TRUE", True, False],
        }
    ).to_excel(src, index=False)
    out = tmp_path / "out.xlsx"
    assert so.main([str(src), "-o", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Safety urgent:  2" in printed
    assert "Hand-checked safety faults not tagged safety urgent: 1" in printed
    missed = pd.read_excel(out, sheet_name="missed safety")
    assert missed["message_text"].tolist() == ["Seat feels wobbly"]


def test_no_hand_check_column_means_no_comparison(output):
    _, printed = output
    assert "Hand-checked" not in printed
