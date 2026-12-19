# fault-triage

Sorts vehicle fault messages by urgency and books each one into a service slot.

Every message gets one **tag** and one **fix path**:

| Tag | Fix path | Booked into |
|---|---|---|
| `safety_urgent` | `tow_same_day` | service center bay |
| `soon` | `service_center_this_week` | service center bay (what's left after urgent) |
| `routine` | `remote_software_fix` | remote OTA / diagnostic slot |
| `routine` | `mobile_tech_driveway` | mobile service visit |

## Rules

Checked in order. The first match wins.

1. **Safety urgent**: the code is ABS_w002, EPAS_w202, EPAS_a191, BRK_w003,
   BRK_a001 or ESP_w003, or the text mentions brakes or steering, or it
   describes their symptoms. Symptoms include a soft or sinking pedal, a pedal
   that goes further down than it used to, pulling to one side, taking longer
   to stop, grinding when stopping, and a heavy or loose wheel.
2. **Soon**: the code or message_id is MSG-10037 or MSG-10008, or the text
   describes a drivable fault, such as a suspension clunk, a knock over bumps
   or a range drop.
3. **Routine**: everything else. It's a remote fix when the problem is
   software (UI_ codes, the screen, an update, the app, the phone key, login
   or pairing). Otherwise a mobile tech goes to the driveway.

The patterns are in `src/fault_triage/rules.py`. The full prompt the rules
came from is in [docs/triage_prompt.md](docs/triage_prompt.md).

## Setup

```sh
pip install -e ".[test,app]"
```

Put the overnight fault file and the week's open slots file in a folder named
`Input file` at the repo root. The folder is git-ignored, so fault data stays
off GitHub.

## 1. Sort the overnight batch

```sh
python scripts/sort_overnight.py "Input file"
```

This writes `sorted_overnight.xlsx`. The `sorted` sheet lists every message with
its tag and fix path, safety urgent first. Rows that fail validation are on the
`rejected` sheet, with the reason. If the input has a
`hand_checked_safety_fault` column, any hand-checked row the rules missed
is listed on a `missed safety` sheet.

## 2. Book service slots

```sh
python scripts/book_service.py sorted_overnight.xlsx
```

This writes `booked_service.xlsx`. Faults are booked in the order of the table
above, earliest received first. No slot, technician or bay is ever booked
twice.

Faults that don't fit this week are booked into next week. Give the next
week's slots with `--next-week-slots FILE`. Without it, this week's slots are
copied 7 days ahead, and their slot IDs end in `-NW` so you can check them
against the real calendar.

## 3. Morning Fault Queue app

```sh
streamlit run app.py
```

This shows the newest sorted and booked files as one table per tag, with
filters for tag, date and fix path. Rows in `-NW` slots are highlighted. A
form lets you paste a new fault message: the app triages it, books the next
free slot, and adds it to the queue (saved to `queue_additions.csv`).

## In Python

```python
from fault_triage import triage

triage("NONE", "The pedal sinks before the car slows")
# tag=safety_urgent, fix_path=tow_same_day
```

## API key

Create a file named `.env` in the repo folder with one line,
`OPENROUTER_API_KEY=your-key`. `.env` is git-ignored. Read the key with
`fault_triage.config.openrouter_api_key()`.

## Tests

```sh
pytest
```
