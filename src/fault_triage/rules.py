"""Urgency rules: sort a fault message into a tag and pick its fix path.

Rules are checked in order and the first match wins:

1. Safety urgent: the code is in SAFETY_URGENT_CODES, or message_text mentions
   brakes or steering in any form (brake, braking, steer, steering, ...).
2. Soon: the code is in SOON_CODES.
3. Routine: the code is in ROUTINE_CODES. A software problem gets a remote fix,
   anything else gets a mobile tech at the driveway.

A code in none of the lists, with no brake or steering wording, raises
NeedsReview instead of guessing a tag.
"""

import re

from .models import FaultMessage, FixPath, TriagedFault, UrgencyTag

SAFETY_URGENT_CODES = frozenset(
    {"ABS_w002", "EPAS_w202", "EPAS_a191", "BRK_w003", "BRK_a001"}
)
# Drivable faults, such as a suspension clunk or a range drop.
SOON_CODES = frozenset({"MSG-10037", "MSG-10008", "ESP_w003"})
# Comfort or convenience items.
ROUTINE_CODES = frozenset({"HVAC_w003", "CP_a004", "UI_a004", "WIP_w001"})

# Routine codes whose problem is software unless the text says otherwise.
SOFTWARE_CODE_PREFIXES = ("UI_",)

SAFETY_KEYWORDS = re.compile(r"\b(brak\w*|steer\w*)", re.IGNORECASE)
SOFTWARE_KEYWORDS = re.compile(
    r"\b(software|firmware|update|reboot\w*|restart\w*|screen|display|app|"
    r"bluetooth|wi-?fi|connectivity|glitch\w*|freez\w*|unresponsive)\b",
    re.IGNORECASE,
)


class NeedsReview(ValueError):
    """The fault matched no rule. A person has to tag it."""


def _is_software(msg: FaultMessage) -> bool:
    return msg.vehicle_alert_code.startswith(SOFTWARE_CODE_PREFIXES) or bool(
        SOFTWARE_KEYWORDS.search(msg.message_text)
    )


def triage(vehicle_alert_code: str, message_text: str) -> TriagedFault:
    """Return the triaged record for one fault message, or raise NeedsReview."""
    msg = FaultMessage(vehicle_alert_code=vehicle_alert_code, message_text=message_text)
    code = msg.vehicle_alert_code

    if code in SAFETY_URGENT_CODES or SAFETY_KEYWORDS.search(msg.message_text):
        tag, fix = UrgencyTag.SAFETY_URGENT, FixPath.TOW_SAME_DAY
    elif code in SOON_CODES:
        tag, fix = UrgencyTag.SOON, FixPath.SERVICE_CENTER_THIS_WEEK
    elif code in ROUTINE_CODES:
        tag = UrgencyTag.ROUTINE
        fix = (
            FixPath.REMOTE_SOFTWARE_FIX
            if _is_software(msg)
            else FixPath.MOBILE_TECH_DRIVEWAY
        )
    else:
        raise NeedsReview(f"No rule matches code {code!r}; tag it by hand.")

    return TriagedFault(
        vehicle_alert_code=code, message_text=msg.message_text, tag=tag, fix_path=fix
    )
