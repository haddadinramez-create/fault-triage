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
def test_unlisted_code_without_keywords_is_routine_mobile_tech(code):
    rec = triage(code, "Something odd")
    assert (rec.tag, rec.fix_path) == (UrgencyTag.ROUTINE, FixPath.MOBILE_TECH_DRIVEWAY)


def test_missing_code_with_brake_text_is_recorded_as_none():
    rec = triage(None, "Brake pedal feels soft")
    assert rec.vehicle_alert_code == "NONE"
    assert rec.fix_path is FixPath.TOW_SAME_DAY


@pytest.mark.parametrize(
    "text",
    ["Suspension clunk", "Front suspension noise", "Range drop", "Reduced range overnight"],
)
def test_drivable_message_text_is_soon(text):
    for code in ["XYZ_w999", "NONE", "HVAC_w003"]:
        rec = triage(code, text)
        assert (rec.tag, rec.fix_path) == (
            UrgencyTag.SOON,
            FixPath.SERVICE_CENTER_THIS_WEEK,
        )


def test_brake_or_steering_beats_drivable_wording():
    assert triage("MSG-10037", "Steering rack clunk").tag is UrgencyTag.SAFETY_URGENT


def test_safety_code_beats_drivable_wording():
    assert triage("ESP_w003", "Range drop").tag is UrgencyTag.SAFETY_URGENT


@pytest.mark.parametrize(
    "text",
    [
        "pedal feels soft this evening",
        "Pedal feels spongy after the long descent",
        "tugs to the left when stopping",
        "Pulls hard to the right",
        "Pedal goes to the floor",
        "Takes longer to stop than usual",
        "Car would not stop at the light",
        "Grinding noise when stopping",
        "Shudder when slowing down",
        "Wheel feels heavy at low speed",
        "Hard to turn in the car park",
        "ABS light came on",
    ],
)
def test_indirect_brake_or_steering_symptoms_are_safety_urgent(text):
    for code in ["NONE", "XYZ_w999", "HVAC_w003", "MSG-10037"]:
        rec = triage(code, text)
        assert (rec.tag, rec.fix_path) == (
            UrgencyTag.SAFETY_URGENT,
            FixPath.TOW_SAME_DAY,
        )


@pytest.mark.parametrize(
    "text",
    [
        "Accelerator pedal sticky",
        "Wheel arch trim loose",
        "Rear camera stopped working",
        "Charging stopped at 80%",
        "Music stops when phone connects",
        "Seat heater not working",
    ],
)
def test_unrelated_text_is_not_safety(text):
    assert triage("XYZ_w999", text).tag is UrgencyTag.ROUTINE


@pytest.mark.parametrize(
    "text",
    [
        # Phrasings from the 16 November 2026 overnight batch.
        "when I press the pedal at traffic lights there is a grinding feel",
        "When I stop the wheel tugs a little to the left",
        "There's a grinding noise from the front wheels when I'm stopped at the lights",
        "the car pulls gently to the right on a straight, flat road",
    ],
)
def test_overnight_batch_misses_are_safety_urgent(text):
    assert triage("NONE", text).tag is UrgencyTag.SAFETY_URGENT


def test_stopped_working_is_not_a_stopping_problem():
    rec = triage("NONE", "The wiper motor hums but has not stopped working")
    assert rec.tag is UrgencyTag.ROUTINE


@pytest.mark.parametrize(
    "text",
    [
        # Range and knock phrasings from the 16 November 2026 overnight batch.
        "Range has dropped a lot since the cold snap.",
        "Range estimate has dropped quite a bit since the cold snap",
        "the estimated range on my car dropped by about forty kilometres overnight",
        "Owner reports estimated range fell sharply overnight after the cold snap",
        "Owner says the range is coming in well short of what the car used to do",
        "There is a bit of a knock from the back end when I go over speed bumps",
    ],
)
def test_overnight_batch_drivable_wording_is_soon(text):
    rec = triage("NONE", text)
    assert rec.tag is UrgencyTag.SOON
    assert rec.fix_path is FixPath.SERVICE_CENTER_THIS_WEEK


def test_soon_message_id_matches_without_code():
    assert triage("NONE", "Something feels off", "MSG-10008").tag is UrgencyTag.SOON
    assert triage("NONE", "Something feels off", "MSG-99999").tag is UrgencyTag.ROUTINE


def test_knock_inside_dash_is_not_soon():
    rec = triage("HVAC_w003", "the heater fan rattles, like something is knocking inside the dash")
    assert rec.tag is UrgencyTag.ROUTINE


@pytest.mark.parametrize(
    "text, fix",
    [
        # No-code messages from the 16 November 2026 overnight batch.
        ("The app keeps looping me back to the password screen", FixPath.REMOTE_SOFTWARE_FIX),
        ("My phone key won't unlock the car in the garage", FixPath.REMOTE_SOFTWARE_FIX),
        ("Phone key won't pair with the car since the update", FixPath.REMOTE_SOFTWARE_FIX),
        ("The screen brightness keeps flickering at night", FixPath.REMOTE_SOFTWARE_FIX),
        ("Driver wiper is skipping across the windscreen", FixPath.MOBILE_TECH_DRIVEWAY),
        ("Wiper grinds when it parks. The blades still clear the screen fine.",
         FixPath.MOBILE_TECH_DRIVEWAY),
        ("Rear door handle sticks. No warning shown on screen.", FixPath.MOBILE_TECH_DRIVEWAY),
        ("Rattle from the rear seat area over bumps", FixPath.MOBILE_TECH_DRIVEWAY),
    ],
)
def test_no_code_messages_are_routine_with_a_fix_path(text, fix):
    rec = triage("NONE", text)
    assert (rec.tag, rec.fix_path) == (UrgencyTag.ROUTINE, fix)


def test_listed_routine_codes_keep_the_original_software_check():
    # "on the screen" still means software for the listed routine codes.
    rec = triage("HVAC_w003", "Heater is slow. No warning on screen.")
    assert rec.fix_path is FixPath.REMOTE_SOFTWARE_FIX


@pytest.mark.parametrize(
    "text",
    [
        "One small thing I noticed coming back down 50 is that the pedal goes further "
        "down than it used to before the car really slows, and there's a faint grinding "
        "when I come to a full stop.",
        "the pedal goes further down than before",
        "pedal has to go deeper before the car slows",
        "a faint grinding when I come to a full stop",
        "grinding sound as I come to a stop at the lights",
    ],
)
def test_pedal_further_and_grinding_at_a_full_stop_are_safety_urgent(text):
    assert triage("NONE", text).tag is UrgencyTag.SAFETY_URGENT


def test_accelerator_pedal_further_is_not_safety():
    assert triage("NONE", "I pressed the accelerator pedal further").tag is UrgencyTag.ROUTINE
