"""Urgency rules: sort a fault message into a tag and pick its fix path.

Rules are checked in order and the first match wins:

1. Safety urgent: the code is in SAFETY_URGENT_CODES, or message_text mentions
   brakes or steering in any form (brake, braking, steer, steering, ...), or
   describes a brake or steering symptom without naming it (see
   SAFETY_SYMPTOMS), such as "pedal feels soft" or "tugs to the left when
   stopping".
2. Soon: the code or the message_id is in SOON_CODES, or message_text
   describes a drivable fault such as a suspension clunk or knock, or a range
   drop in any wording ("range has dropped", "range estimate fell").
3. Routine: everything else, including ROUTINE_CODES. A software problem gets a remote fix,
   anything else gets a mobile tech at the driveway. Software means the code
   starts with UI_, or the text is about the screen, an update or an app.

A code in none of the lists (including a blank code or "NONE") that does not
match rule 1 or 2 is routine too, so every message gets a fix path and a
slot. Software wording also covers phone key, login, password, pairing and
account problems.
"""

import re

from .models import FaultMessage, FixPath, TriagedFault, UrgencyTag

SAFETY_URGENT_CODES = frozenset(
    {"ABS_w002", "EPAS_w202", "EPAS_a191", "BRK_w003", "BRK_a001", "ESP_w003"}
)
# Drivable faults, such as a suspension clunk or a range drop. These are
# message_id values in the overnight batch, so triage() matches them against
# both the alert code and the message_id.
SOON_CODES = frozenset({"MSG-10037", "MSG-10008"})
# Comfort or convenience items.
ROUTINE_CODES = frozenset({"HVAC_w003", "CP_a004", "UI_a004", "WIP_w001"})

# message_text wording for drivable faults.
DRIVABLE_KEYWORDS = re.compile(
    r"(suspension|clunk\w*|"
    # A knock over bumps is the suspension; a knock "inside the dash" is not.
    r"\bknock\w*\b.{0,60}?\b(over|bumps?|potholes?|dips?)\b|"
    r"\brange\s+(drop\w*|loss|reduc\w*|decreas\w*)|"
    r"(reduced|lower|lost)\s+range|"
    # "range has dropped", "range estimate fell sharply", "range is lower",
    # "range is coming in well short", "range dropping faster".
    r"\brange\b.{0,40}?\b(drop\w*|fell|fall\w*|lower|less|short|down|"
    r"reduc\w*|decreas\w*))",
    re.IGNORECASE,
)

# Routine codes whose problem is software unless the text says otherwise.
SOFTWARE_CODE_PREFIXES = ("UI_",)

SAFETY_KEYWORDS = re.compile(r"\b(brak\w*|steer\w*)", re.IGNORECASE)

# Brake and steering symptoms that drivers describe without saying "brake" or
# "steering". Each entry is one plain-language pattern.
_PEDAL = r"(?<!accelerator )(?<!throttle )(?<!gas )\bpedal\b"
_SIDE = r"(to\s+(the\s+)?)?(left|right|one\s+side)"
# A stop, but not "stopped working" (a broken part, not a car stopping).
_STOP = (
    r"(stop\w*\b(?!\s+working)|slow\w*\s+down|slowing|halt\w*|"
    r"(come|comes|coming|came)\s+to\s+a\s+((full|complete|dead)\s+)?stop)"
)
_ADVERB = (
    r"(a\s+little|a\s+bit|a\s+touch|slightly|gently|lightly|hard|sharply|"
    r"noticeably|badly|strongly|suddenly|always|sometimes)"
)
SAFETY_SYMPTOMS = [
    # Pedal feel: soft, spongy, sinking, to the floor, hard, pulsing.
    rf"{_PEDAL}.{{0,40}}\b(soft\w*|spong\w*|mush\w*|sink\w*|sank|floor\w*|"
    r"low|long\w*|hard\w*|stiff\w*|firm\w*|pulsat\w*|vibrat\w*|throb\w*|"
    r"judder\w*|fade\w*|fading|goes\s+down|travel\w*|grind\w*|scrap\w*|"
    r"grab\w*|drop\w*|further|farther|deeper)",
    rf"\b(soft|spongy|mushy|sinking|low)\s+{_PEDAL}",
    # Pulling to one side.
    rf"\b(pull\w*|tug\w*|veer\w*|drift\w*|dart\w*|wander\w*|yank\w*|jerk\w*)"
    rf"\s+({_ADVERB}\s+)?{_SIDE}",
    # Stopping distance or failure to stop.
    rf"\b(longer|slow\w*|hard|harder|difficult|struggl\w*|failed|fail\w*|"
    rf"won'?t|will\s+not|didn'?t|did\s+not|doesn'?t|does\s+not|not)\s+(to\s+)?{_STOP}",
    r"\bstopping\s+(distance|power)",
    # Noise or shake while stopping.
    rf"\b(grind\w*|squeal\w*|screech\w*|shudder\w*|judder\w*|shak\w*|"
    rf"vibrat\w*|pulsat\w*|wobbl\w*)\b.{{0,50}}\b(when|while|on|as)\s+"
    rf"((i'?m|i\s+am|i|we|we'?re|the\s+car\s+is|it'?s|it\s+is)\s+)?{_STOP}",
    # Wheel feel: heavy, stiff, loose, hard to turn.
    r"\bwheel\s+((feels?|felt|is|was|got|gets|went|has|seems?)\s+)?"
    r"((very|really|a\s+bit|too|so|suddenly)\s+)?(heavy|stiff\w*|loose|play|"
    r"hard\s+to\s+turn|locks?|locked|locking|binds?|binding|notchy)\b",
    r"\bhard\s+to\s+turn\b",
    # Brake parts named on their own.
    r"\b(abs|calipers?|rotors?|brake\s*fluid|master\s+cylinder|tie\s+rods?|"
    r"power\s+assist)\b",
]
SAFETY_SYMPTOM_RE = re.compile("|".join(f"(?:{p})" for p in SAFETY_SYMPTOMS), re.IGNORECASE)


def is_safety_text(text: str) -> bool:
    """True when the text mentions brakes or steering, directly or as a symptom."""
    return bool(SAFETY_KEYWORDS.search(text) or SAFETY_SYMPTOM_RE.search(text))
SOFTWARE_KEYWORDS = re.compile(
    r"(screen|\bupdat\w*|\bapps?\b)",
    re.IGNORECASE,
)
# Stricter software wording for messages whose code is on no list: the screen
# itself (not the windscreen, and not "no warning on screen"), an update, the
# app, the phone key, logging in, passwords, pairing or the account.
UNLISTED_SOFTWARE_KEYWORDS = re.compile(
    r"((?<!wind)screen|\bupdat\w*|\bapps?\b|phone\s+key|\blog\s*(in|out)\b|"
    r"\blogging\b|password|sign(ed|ing)?\s+in\b|\bpair\w*|\baccount\b)",
    re.IGNORECASE,
)

NO_CODE = "NONE"


# Mentions of the screen as a place to read something ("no code on screen",
# "the screen says one wheel is low"), or of wipers clearing the (wind)screen,
# say nothing about a software problem.
SCREEN_AS_PLACE = re.compile(
    r"\b(on|from|in|via)\s+(the\s+)?(touch\s*)?screen\b|"
    r"\bclear\w*\s+the\s+screen\b|"
    r"\bscreen\s+(says|said|shows|showed|reads)\b|"
    r"\b(on|in|from)\s+the\s+app\b",
    re.IGNORECASE,
)


def _is_software(msg: FaultMessage) -> bool:
    if msg.vehicle_alert_code.startswith(SOFTWARE_CODE_PREFIXES):
        return True
    if msg.vehicle_alert_code in ROUTINE_CODES:
        return bool(SOFTWARE_KEYWORDS.search(msg.message_text))
    text = SCREEN_AS_PLACE.sub(" ", msg.message_text)
    return bool(UNLISTED_SOFTWARE_KEYWORDS.search(text))


def triage(
    vehicle_alert_code: str | None, message_text: str, message_id: str | None = None
) -> TriagedFault | None:
    """Return the triaged record for one fault message. Never returns None."""
    code_in = (vehicle_alert_code or "").strip() or NO_CODE
    msg = FaultMessage(vehicle_alert_code=code_in, message_text=message_text)
    code = msg.vehicle_alert_code

    if code in SAFETY_URGENT_CODES or is_safety_text(msg.message_text):
        tag, fix = UrgencyTag.SAFETY_URGENT, FixPath.TOW_SAME_DAY
    elif (
        code in SOON_CODES
        or (message_id or "").strip() in SOON_CODES
        or DRIVABLE_KEYWORDS.search(msg.message_text)
    ):
        tag, fix = UrgencyTag.SOON, FixPath.SERVICE_CENTER_THIS_WEEK
    else:
        # ROUTINE_CODES, and also any other code (NONE, blank, unlisted):
        # every message gets a fix path so that it can be booked.
        tag = UrgencyTag.ROUTINE
        fix = (
            FixPath.REMOTE_SOFTWARE_FIX
            if _is_software(msg)
            else FixPath.MOBILE_TECH_DRIVEWAY
        )

    return TriagedFault(
        vehicle_alert_code=code, message_text=msg.message_text, tag=tag, fix_path=fix
    )
