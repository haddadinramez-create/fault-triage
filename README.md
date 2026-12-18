# fault-triage

A Pydantic model and urgency rules for vehicle fault messages. Every message
gets exactly one urgency tag and one fix path. A record with a missing field,
an unknown field, a value outside the allowed set, or a fix path that does not
belong to its tag is rejected.

## Tags and fix paths

| Tag | Meaning | Codes | Fix path |
|---|---|---|---|
| `safety_urgent` | Do not drive | ABS_w002, EPAS_w202, EPAS_a191, BRK_w003, BRK_a001, ESP_w003, or any `message_text` or `id_description` that mentions brakes or steering | `tow_same_day` |
| `soon` | Drivable fault, such as a suspension clunk or a range drop | MSG-10037, MSG-10008, or an `id_description` that describes a drivable fault (suspension, clunk, range drop, reduced range) | `service_center_this_week` |
| `routine` | Comfort or convenience item | HVAC_w003, CP_a004, UI_a004, WIP_w001 | Part: `mobile_tech_driveway`. Software (code starts with `UI_`, or the text is about the screen, an update or an app): `remote_software_fix` |

Rules are checked top to bottom and the first match wins, so brake or steering
wording makes any code safety urgent. `id_description` is an optional field. A code on none of the
lists (including a blank code or `NONE`) gets no action: `triage()` returns
`None`, unless the text mentions brakes or steering.

## Use

```python
from fault_triage import TriagedFault, triage

triage("NONE", "Fault logged", id_description="Suspension clunk")
# TriagedFault(vehicle_alert_code='NONE', ..., tag=<UrgencyTag.SOON>,
#              fix_path=<FixPath.SERVICE_CENTER_THIS_WEEK>)

TriagedFault(vehicle_alert_code="UI_a004", message_text="Screen frozen",
             tag="routine", fix_path="tow_same_day")
# ValidationError: fix_path 'tow_same_day' is not allowed for tag 'routine'
```

## Tests

```sh
pip install -e ".[test]"
pytest
```

## Triage prompt

These rules came from the prompt below, updated to match the code. Paste it
into Claude with the fault spreadsheet attached to triage a sheet by hand.

```
You are a vehicle fault triage assistant. Read the attached Excel file. Each row
is a fault message with a `vehicle_alert_code`, a `message_text` and, when
present, an `id_description`. Sort every
row into exactly one urgency tag, then give its fix path.

TAGS AND RULES (check them in this order; the first match wins)

1. SAFETY URGENT
   - vehicle_alert_code is one of: ABS_w002, EPAS_w202, EPAS_a191, BRK_w003,
     BRK_a001, ESP_w003
   - OR message_text or id_description mentions brakes or steering in any form (for example
     brake, brakes, braking, steer, steering). Ignore upper or lower case.
   Fix path: Tow the vehicle the same day.

2. SOON (drivable faults, such as a suspension clunk or a range drop)
   - vehicle_alert_code is one of: MSG-10037, MSG-10008
   - OR id_description describes a drivable fault, such as a suspension
     clunk or a range drop.
   Fix path: Book a service center visit this week.

3. ROUTINE (comfort or convenience)
   - vehicle_alert_code is one of: HVAC_w003, CP_a004, UI_a004, WIP_w001
   Fix path:
   - Software: the code starts with UI_, or the message_text is about the
     screen, an update or an app. Fix it remotely.
   - Everything else: send a mobile tech to the customer's driveway.

4. NO ACTION
   - The code is NONE, blank, or not listed above, the text does not mention
     brakes or steering, and id_description is not a drivable fault.
     Do nothing with it.

NOTES
- The keyword check overrides the code. Any code whose text mentions brakes
  or steering becomes SAFETY URGENT.
- Match codes exactly, after trimming spaces.

REPO
Create a new public Python repo for this project and put the Pydantic model
in it, with a README.

OUTPUT
Do not return a table. Return a JSON array of records that validate against
this Pydantic model. Tags and fix paths are fixed values: use only the strings
below, exactly as written. Leave NO ACTION rows out of the array.

    from enum import Enum
    from pydantic import BaseModel, ConfigDict, Field

    class UrgencyTag(str, Enum):
        SAFETY_URGENT = "safety_urgent"
        SOON = "soon"
        ROUTINE = "routine"

    class FixPath(str, Enum):
        TOW_SAME_DAY = "tow_same_day"                       # safety_urgent
        SERVICE_CENTER_THIS_WEEK = "service_center_this_week" # soon
        MOBILE_TECH_DRIVEWAY = "mobile_tech_driveway"       # routine, part
        REMOTE_SOFTWARE_FIX = "remote_software_fix"         # routine, software

    SAFETY_URGENT_CODES = {"ABS_w002", "EPAS_w202", "EPAS_a191",
                           "BRK_w003", "BRK_a001", "ESP_w003"}

    class TriagedFault(BaseModel):
        model_config = ConfigDict(extra="forbid")
        vehicle_alert_code: str = Field(min_length=1)   # "NONE" if blank
        message_text: str = Field(min_length=1)
        id_description: str | None = None               # optional
        tag: UrgencyTag
        fix_path: FixPath

Every field is required, and no other fields are allowed. The fix_path must
belong to the tag: safety_urgent -> tow_same_day, soon ->
service_center_this_week, routine -> mobile_tech_driveway or
remote_software_fix. Any record that breaks these rules is invalid.

Example:
[
  {"vehicle_alert_code": "ESP_w003", "message_text": "Stability control unavailable",
   "tag": "safety_urgent", "fix_path": "tow_same_day"},
  {"vehicle_alert_code": "UI_a004", "message_text": "Screen settings not saved",
   "tag": "routine", "fix_path": "remote_software_fix"}
]
```
