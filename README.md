# fault-triage

A Pydantic model and urgency rules for vehicle fault messages. Every message
gets exactly one urgency tag and one fix path. A record with a missing field,
an unknown field, a value outside the allowed set, or a fix path that does not
belong to its tag is rejected.

## Tags and fix paths

| Tag | Meaning | Codes | Fix path |
|---|---|---|---|
| `safety_urgent` | Do not drive | ABS_w002, EPAS_w202, EPAS_a191, BRK_w003, BRK_a001, ESP_w003, or any message that mentions brakes or steering, by name or by symptom (see below) | `tow_same_day` |
| `soon` | Drivable fault, such as a suspension clunk or a range drop | MSG-10037, MSG-10008 (as alert code or message_id), or a `message_text` that describes a drivable fault (suspension, clunk, knock over bumps, range drop in any wording) | `service_center_this_week` |
| `routine` | Comfort or convenience item, and every other message | HVAC_w003, CP_a004, UI_a004, WIP_w001, and any other code (NONE, blank, unlisted) that is not safety urgent or soon | Part: `mobile_tech_driveway`. Software: `remote_software_fix`. For the listed codes, software means the code starts with `UI_` or the text is about the screen, an update or an app. For any other code, it means the text is about the screen itself, an update, the app, the phone key, logging in, a password, pairing or the account. A screen mentioned only as where a warning shows ("no warning on screen") and the windscreen don't count |

Brake and steering symptoms count even when the message never says "brake"
or "steering". These include a pedal that feels soft, spongy, sinking or
goes to the floor, goes further or deeper than it used to, or grinds; pulling, tugging or veering to one side
(also "tugs a little" or "pulls gently"); taking longer to
stop or not stopping; grinding, squealing or shuddering when stopping or coming to a (full) stop; a
wheel that feels heavy, stiff, loose or hard to turn; and ABS, calipers,
rotors or brake fluid. The patterns are in `SAFETY_SYMPTOMS` in
`src/fault_triage/rules.py`. A pedal named as the accelerator, throttle or
gas pedal does not count.

Rules are checked top to bottom and the first match wins, so brake or steering
wording in `message_text` makes any code safety urgent. A code on none of the
lists (including a blank code or `NONE`) is routine unless the text mentions
brakes or steering or describes a drivable fault, so every message gets a fix
path and a slot. `triage()` no longer returns `None`.

## Use

```python
from fault_triage import TriagedFault, triage

triage("MSG-10037", "Range dropped 15% overnight")
# TriagedFault(vehicle_alert_code='MSG-10037', ..., tag=<UrgencyTag.SOON>,
#              fix_path=<FixPath.SERVICE_CENTER_THIS_WEEK>)

TriagedFault(vehicle_alert_code="UI_a004", message_text="Screen frozen",
             tag="routine", fix_path="tow_same_day")
# ValidationError: fix_path 'tow_same_day' is not allowed for tag 'routine'
```

## Overnight batch sort

`scripts/sort_overnight.py` sorts every fault message in an Excel or CSV file with
these rules. It reads the first sheet of each file, which needs a
`vehicle_alert_code` column and a `message_text` column (header case and
spaces do not matter). Each row is checked with the Pydantic model, and a bad
row is logged with its row number and reason. It never stops the run.

On Windows, from the repo folder:

```bat
cd C:\Users\hadda\OneDrive\Documents\Projects\Tesla_Triage\fault-triage
pip install -e .
python scripts\sort_overnight.py "Input file"
```

The input can be one Excel (`.xlsx`, `.xlsm`, `.xls`) or CSV file, or a folder
of them. The format is read from the file's content, so it works when Windows
hides the extension or the file has none. If a folder has no usable file, the
error lists the files it did see. With no input given, the script reads the
`Input file` folder at the repo root. Use `-o` to choose
the output path. The default is `sorted_overnight.xlsx` in the current folder.

The output workbook has three sheets:

| Sheet | Contents |
|---|---|
| `sorted` | Original columns plus `tag` and `fix_path`, safety urgent first, then soon, then routine |
| `no action` | Rows that match no rule (now always empty: every message gets a tag) |
| `rejected` | Rows that failed validation, with `excel_row` and `reason` |
| `missed safety` | Only when the input has a `hand_checked_safety_fault` column: rows marked TRUE there that the rules did not tag safety urgent |

Every sheet starts with `source_file` and `excel_row`, so you can find each
row in the input. The script ends with a summary, and the counts always add
up to the total:

```
Total rows:     12
Safety urgent:  4
Soon:           2
Routine:        5
No action:      0
Rejected:       1
```

If the input has a `hand_checked_safety_fault` column, the summary adds one
more line, "Hand-checked safety faults not tagged safety urgent: N", and each
of those rows is logged. N should be 0.

The `Input file` folder and `sorted_overnight.xlsx` are git-ignored, so fault
data stays off GitHub.

## Book service slots

`scripts/book_service.py` takes the `sorted` sheet from `sorted_overnight.xlsx`
and books each fault into an open slot from the week's service slots file
(columns `slot_id`, `slot_date`, `slot_start_time`, `duration_minutes`,
`slot_type`, `bay_id`, `technician_id`, `status`).

Booking rules, in this order:

| Order | Faults | Slot type |
|---|---|---|
| 1 | `safety_urgent` | `service_center_bay` |
| 2 | `soon` | `service_center_bay` slots left after urgent |
| 3 | `routine` + `remote_software_fix` | `remote_ota_or_diagnostic` |
| 4 | `routine` + `mobile_tech_driveway` | `mobile_service_visit` |

Within each group, the fault received first (`received_at`) gets the earliest
open slot. Only slots with status `open` are used, and `support_callback`
slots are not booked. A slot is never used twice, and a technician or a
physical bay is never booked into two overlapping slots (`REMOTE-DESK` is
shared, so overlaps there are fine). Faults with no slot left go to next week.

On Windows, from the repo folder, after running `sort_overnight.py`:

```bat
python scripts\book_service.py sorted_overnight.xlsx
```

With no `--slots` option, the script finds the slots file in the
`Input file` folder by its `slot_id` and `slot_type` columns. It writes
`booked_service.xlsx` (change it with `-o`) with these sheets:

| Sheet | Contents |
|---|---|
| `bookings` | Each fault with the slot it got |
| `next week` | Faults with no slot this week, and the slot type they need |
| `slots left` | Open slots nobody was booked into |
| `report` | Booked this week and next week per fault type, then booked and left per slot type |

At the end it checks that no slot, fault, technician or bay is double booked.
It stops with an error if any is, and otherwise prints the report.

`sort_overnight.py` skips the slots file when it reads the `Input file`
folder, so both files can live there.

## API key

The OpenRouter key goes in a `.env` file in the repo's top folder, which git
ignores, so the key never shows up in the code or on GitHub.

```sh
cp .env.example .env
```

Then edit `.env` so it holds one line, with no quotes or spaces:

```
OPENROUTER_API_KEY=sk-or-your-key
```

Code reads it by name:

```python
from fault_triage.config import openrouter_api_key

key = openrouter_api_key()  # loads .env, then os.getenv("OPENROUTER_API_KEY")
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

## Morning Fault Queue app

`app.py` is a Streamlit page for the start of the day:

```
pip install -e ".[app]"
streamlit run app.py
```

It reads the newest `sorted_overnight*.xlsx` and `booked_service*.xlsx` in the
repo folder or its `runs/` folder (or the folder you type in the sidebar), and
shows one table per tag: safety urgent, then soon, then routine, each ordered
by earliest booked slot. The sidebar filters by tag, slot date and fix path
(tow, remote, mobile tech, service center). The header counts faults booked
this week and next week. Rows in an assumed next-week slot (`slot_id` ending
in `-NW`) are highlighted so you can check them against the real calendar.

The "Add a fault message" form takes a message_id, vehicle_alert_code and
message_text, runs them through `triage()`, and books the earliest open slot
of the right type that no other booking is using and that doesn't clash with
the same technician or bay. Added faults are saved to `queue_additions.csv`
next to the booked_service file. The output workbooks are never changed.
