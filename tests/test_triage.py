import pytest
from pydantic import ValidationError

from fault_triage import FixPath, TriagedFault, UrgencyTag, triage

VALID = {
    "vehicle_alert_code": "ABS_w002",
    "message_text": "ABS disabled",
    "tag": "safety_urgent",
    "fix_path": "tow_same_day",
}


# --- Model validation -------------------------------------------------------


def test_valid_record_is_accepted():
    rec = TriagedFault(**VALID)
    assert rec.tag is UrgencyTag.SAFETY_URGENT
    assert rec.fix_path is FixPath.TOW_SAME_DAY


def test_id_description_is_optional():
    assert TriagedFault(**VALID).id_description is None
    rec = TriagedFault(**VALID, id_description="Brake pressure low")
    assert rec.id_description == "Brake pressure low"


@pytest.mark.parametrize("field", list(VALID))
def test_missing_field_is_rejected(field):
    data = {k: v for k, v in VALID.items() if k != field}
    with pytest.raises(ValidationError):
        TriagedFault(**data)


@pytest.mark.parametrize("field", ["vehicle_alert_code", "message_text"])
def test_blank_text_is_rejected(field):
    with pytest.raises(ValidationError):
        TriagedFault(**{**VALID, field: "   "})


@pytest.mark.parametrize(
    "field,value", [("tag", "critical"), ("fix_path", "ignore_it")]
)
def test_value_outside_allowed_set_is_rejected(field, value):
    with pytest.raises(ValidationError):
        TriagedFault(**{**VALID, field: value})


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError):
        TriagedFault(**VALID, priority="high")


@pytest.mark.parametrize(
    "tag,fix_path",
    [
        ("safety_urgent", "remote_software_fix"),
        ("soon", "tow_same_day"),
        ("routine", "service_center_this_week"),
    ],
)
def test_fix_path_must_match_tag(tag, fix_path):
    with pytest.raises(ValidationError, match="not allowed for tag"):
        TriagedFault(**{**VALID, "tag": tag, "fix_path": fix_path})


def test_exactly_three_tags_and_four_fix_paths():
    assert len(UrgencyTag) == 3
    assert len(FixPath) == 4


# --- Rules ------------------------------------------------------------------


@pytest.mark.parametrize(
    "code", ["ABS_w002", "EPAS_w202", "EPAS_a191", "BRK_w003", "BRK_a001", "ESP_w003"]
)
def test_safety_urgent_codes(code):
    rec = triage(code, "fault detected")
    assert (rec.tag, rec.fix_path) == (UrgencyTag.SAFETY_URGENT, FixPath.TOW_SAME_DAY)


@pytest.mark.parametrize("code", ["MSG-10037", "MSG-10008"])
def test_soon_codes(code):
    rec = triage(code, "Suspension clunk over bumps")
    assert (rec.tag, rec.fix_path) == (
        UrgencyTag.SOON,
        FixPath.SERVICE_CENTER_THIS_WEEK,
    )


@pytest.mark.parametrize(
    "code,text,fix",
    [
        ("HVAC_w003", "Cabin fan noisy", FixPath.MOBILE_TECH_DRIVEWAY),
        ("WIP_w001", "Wiper blade worn", FixPath.MOBILE_TECH_DRIVEWAY),
        ("CP_a004", "Charge port door stuck", FixPath.MOBILE_TECH_DRIVEWAY),
        ("CP_a004", "Charge port firmware update failed", FixPath.REMOTE_SOFTWARE_FIX),
        ("UI_a004", "Settings not saved", FixPath.REMOTE_SOFTWARE_FIX),
        ("HVAC_w003", "Climate screen blank", FixPath.REMOTE_SOFTWARE_FIX),
        ("WIP_w001", "Wipers stuck after update", FixPath.REMOTE_SOFTWARE_FIX),
        ("HVAC_w003", "Climate control not working from phone app", FixPath.REMOTE_SOFTWARE_FIX),
    ],
)
def test_routine_codes(code, text, fix):
    rec = triage(code, text)
    assert (rec.tag, rec.fix_path) == (UrgencyTag.ROUTINE, fix)


@pytest.mark.parametrize(
    "text", ["Regen BRAKING reduced", "Brakes feel soft", "Steering assist reduced"]
)
def test_brake_or_steering_wording_forces_safety_urgent(text):
    for code in ["HVAC_w003", "MSG-10037", "UNKNOWN_x1", "NONE", "", None]:
        assert triage(code, text).tag is UrgencyTag.SAFETY_URGENT


def test_codes_are_trimmed():
    assert triage("  MSG-10008 ", "range drop").tag is UrgencyTag.SOON


@pytest.mark.parametrize("code", ["XYZ_w999", "NONE", "", None])
def test_unlisted_code_without_keywords_gets_no_action(code):
    assert triage(code, "Something odd") is None


def test_missing_code_with_brake_text_is_recorded_as_none():
    rec = triage(None, "Brake pedal feels soft")
    assert rec.vehicle_alert_code == "NONE"
    assert rec.fix_path is FixPath.TOW_SAME_DAY


@pytest.mark.parametrize(
    "desc",
    ["Suspension clunk", "Front suspension noise", "Range drop", "Reduced range overnight"],
)
def test_drivable_id_description_is_soon(desc):
    for code in ["XYZ_w999", "NONE", "HVAC_w003"]:
        rec = triage(code, "Fault logged", desc)
        assert (rec.tag, rec.fix_path) == (
            UrgencyTag.SOON,
            FixPath.SERVICE_CENTER_THIS_WEEK,
        )
        assert rec.id_description == desc


def test_brake_or_steering_in_id_description_is_safety_urgent():
    rec = triage("MSG-10037", "Fault logged", "Steering rack clunk")
    assert rec.tag is UrgencyTag.SAFETY_URGENT


def test_safety_code_beats_drivable_description():
    assert triage("ESP_w003", "Fault logged", "Range drop").tag is UrgencyTag.SAFETY_URGENT


def test_unrelated_id_description_changes_nothing():
    assert triage("XYZ_w999", "Something odd", "Cabin light flicker") is None
