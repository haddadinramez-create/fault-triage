"""Urgency rules: sort a fault message into a tag and pick its fix path.

Rules are checked in order and the first match wins:

1. Safety urgent: the code is in SAFETY_URGENT_CODES, or message_text or
   id_description mentions brakes or steering in any form (brake, braking,
   steer, steering, ...).
2. Soon: the code is in SOON_CODES, or id_description describes a drivable
   fault such as a suspension clunk or a range drop.
3. Routine: the code is in ROUTINE_CODES. A software problem gets a remote fix,
   anything else gets a mobile tech at the driveway. Software means the code
   starts with UI_, or the text is about the screen, an update or an app.

A code in none of the lists (including a blank code or "NONE") gets no tag
and no action: triage() returns None. The brake or steering check in rule 1
still applies to those codes.
"""

import re

from .models import FaultMessage, FixPath, TriagedFault, UrgencyTag

SAFETY_URGENT_CODES = frozenset(
    {"ABS_w002", "EPAS_w202", "EPAS_a191", "BRK_w003", "BRK_a001", "ESP_w003"}
)
# Drivable faults, such as a suspension clunk or a range drop.
SOON_CODES = frozenset({"MSG-10037", "MSG-10008"})
# Comfort or convenience items.
ROUTINE_CODES = frozenset({"HVAC_w003", "CP_a004", "UI_a004", "WIP_w001"})

# id_description wording for drivable faults.
DRIVABLE_KEYWORDS = re.compile(
    r"(suspension|clunk\w*|\brange\s+(drop\w*|loss|reduc\w*|decreas\w*)|"
    r"(reduced|lower|lost)\s+range)",
    re.IGNORECASE,
)

# Routine codes whose problem is software unless the text says otherwise.
SOFTWARE_CODE_PREFIXES = ("UI_",)

SAFETY_KEYWORDS = re.compile(r"\b(brak\w*|steer\w*)", re.IGNORECASE)
SOFTWARE_KEYWORDS = re.compile(
    r"(screen|\bupdat\w*|\bapps?\b)",
    re.IGNORECASE,
)

NO_CODE = "NONE"


def _is_software(msg: FaultMessage) -> bool:
    return msg.vehicle_alert_code.startswith(SOFTWARE_CODE_PREFIXES) or bool(
        SOFTWARE_KEYWORDS.search(msg.message_text)
    )


def triage(
    vehicle_alert_code: str | None,
    message_text: str,
    id_description: str | None = None,
) -> TriagedFault | None:
    """Return the triaged record for one fault message.

    Returns None (no action) when the code matches no list and the text does
    not mention brakes or steering.
    """
    code_in = (vehicle_alert_code or "").strip() or NO_CODE
    msg = FaultMessage(
        vehicle_alert_code=code_in,
        message_text=message_text,
        id_description=(id_description or "").strip() or None,
    )
    code = msg.vehicle_alert_code
    desc = msg.id_description or ""

    if code in SAFETY_URGENT_CODES or SAFETY_KEYWORDS.search(
        f"{msg.message_text} {desc}"
    ):
        tag, fix = UrgencyTag.SAFETY_URGENT, FixPath.TOW_SAME_DAY
    elif code in SOON_CODES or DRIVABLE_KEYWORDS.search(desc):
        tag, fix = UrgencyTag.SOON, FixPath.SERVICE_CENTER_THIS_WEEK
    elif code in ROUTINE_CODES:
        tag = UrgencyTag.ROUTINE
        fix = (
            FixPath.REMOTE_SOFTWARE_FIX
            if _is_software(msg)
            else FixPath.MOBILE_TECH_DRIVEWAY
        )
    else:
        return None

    return TriagedFault(**msg.model_dump(), tag=tag, fix_path=fix)
