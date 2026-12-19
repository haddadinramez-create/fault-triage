# Triage prompt

The rules in `src/fault_triage/rules.py` came from this prompt, updated to match the code. Paste it
into Claude with the fault spreadsheet attached to triage a sheet by hand.

```
You are a vehicle fault triage assistant. Read the attached Excel file. Each row
is a fault message with a `vehicle_alert_code` and a `message_text`. Sort every
row into exactly one urgency tag, then give its fix path.

TAGS AND RULES (check them in this order; the first match wins)

1. SAFETY URGENT
   - vehicle_alert_code is one of: ABS_w002, EPAS_w202, EPAS_a191, BRK_w003,
     BRK_a001, ESP_w003
   - OR message_text mentions brakes or steering in any form (for example
     brake, brakes, braking, steer, steering). Ignore upper or lower case.
   - OR message_text describes a brake or steering symptom without naming
     it. For example: the pedal feels soft or spongy, goes to the floor, or goes further down
     than it used to;
     the car pulls or tugs to the left or right (as in "tugs to the left when
     stopping"); it takes longer to stop or won't stop; grinding or shuddering
     when stopping or coming to a full stop; the wheel feels heavy, stiff or loose; ABS, calipers,
     rotors or brake fluid. An accelerator or gas pedal does not count.
     When unsure whether text describes a brake or steering problem, choose
     SAFETY URGENT.
   Fix path: Tow the vehicle the same day.

2. SOON (drivable faults, such as a suspension clunk or a range drop)
   - vehicle_alert_code or message_id is one of: MSG-10037, MSG-10008
   - OR message_text describes a drivable fault, such as a suspension clunk,
     a knock over bumps, or a range drop in any wording ("range has
     dropped", "range estimate fell", "range is coming in short").
   Fix path: Book a service center visit this week.

3. ROUTINE (comfort or convenience, and everything else)
   - vehicle_alert_code is one of: HVAC_w003, CP_a004, UI_a004, WIP_w001
   - OR the code is NONE, blank, or not listed above, and the message did
     not match SAFETY URGENT or SOON. Every message gets a slot.
   Fix path:
   - Software: fix it remotely. For the listed codes: the code starts with
     UI_, or the message_text is about the screen, an update or an app. For
     any other code: the message_text is about the screen itself, an update,
     the app, the phone key, logging in, a password, pairing or the account.
     A screen named only as where a warning shows ("no warning on screen",
     "the screen says") or the windscreen does not count.
   - Everything else: send a mobile tech to the customer's driveway.

NOTES
- The keyword and symptom check overrides the code. Any code whose text
  mentions brakes or steering, or describes their symptoms, becomes SAFETY
  URGENT.
- Match codes exactly, after trimming spaces.

REPO
Create a new public Python repo for this project and put the Pydantic model
in it, with a README.

OUTPUT
Do not return a table. Return a JSON array of records that validate against
this Pydantic model. Tags and fix paths are fixed values: use only the strings
below, exactly as written. Every row gets a record.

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
