# fault-triage

A Pydantic model and urgency rules for vehicle fault messages. Every message
gets exactly one urgency tag and one fix path. A record with a missing field,
an unknown field, a value outside the allowed set, or a fix path that does not
belong to its tag is rejected.

## Tags and fix paths

| Tag | Meaning | Codes | Fix path |
|---|---|---|---|
| `safety_urgent` | Do not drive | ABS_w002, EPAS_w202, EPAS_a191, BRK_w003, BRK_a001, ESP_w003, or any message that mentions brakes or steering | `tow_same_day` |
| `soon` | Drivable fault, such as a suspension clunk or a range drop | MSG-10037, MSG-10008 | `service_center_this_week` |
| `routine` | Comfort or convenience item | HVAC_w003, CP_a004, UI_a004, WIP_w001 | Part: `mobile_tech_driveway`. Software (code starts with `UI_`, or the text is about the screen, an update or an app): `remote_software_fix` |

Rules are checked top to bottom and the first match wins, so brake or steering
wording in `message_text` makes any code safety urgent. A code on none of the
lists (including a blank code or `NONE`) gets no action: `triage()` returns
`None`, unless the text mentions brakes or steering.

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

## Tests

```sh
pip install -e ".[test]"
pytest
```
