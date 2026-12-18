"""Pydantic models for vehicle fault triage.

A triaged fault record has exactly one urgency tag and one fix path. Both are
fixed allowed values, every field is required, unknown fields are rejected, and
the fix path must be one that the tag allows.
"""

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UrgencyTag(str, Enum):
    """The three urgency tags."""

    SAFETY_URGENT = "safety_urgent"
    """Brake, steering or stability fault. The vehicle should not be driven."""

    SOON = "soon"
    """Drivable fault, such as a suspension clunk or a range drop."""

    ROUTINE = "routine"
    """Comfort or convenience item."""


class FixPath(str, Enum):
    """The four fix paths: how the problem gets handled."""

    TOW_SAME_DAY = "tow_same_day"
    SERVICE_CENTER_THIS_WEEK = "service_center_this_week"
    MOBILE_TECH_DRIVEWAY = "mobile_tech_driveway"
    REMOTE_SOFTWARE_FIX = "remote_software_fix"


ALLOWED_FIX_PATHS: dict[UrgencyTag, frozenset[FixPath]] = {
    UrgencyTag.SAFETY_URGENT: frozenset({FixPath.TOW_SAME_DAY}),
    UrgencyTag.SOON: frozenset({FixPath.SERVICE_CENTER_THIS_WEEK}),
    # Routine: physical parts get a mobile tech at the driveway,
    # software problems get fixed remotely.
    UrgencyTag.ROUTINE: frozenset(
        {FixPath.MOBILE_TECH_DRIVEWAY, FixPath.REMOTE_SOFTWARE_FIX}
    ),
}


class FaultMessage(BaseModel):
    """A raw fault message, as read from the fault spreadsheet."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    vehicle_alert_code: str = Field(min_length=1)
    message_text: str = Field(min_length=1)
    # Optional description of the fault id, such as "Suspension clunk".
    id_description: str | None = None


class TriagedFault(FaultMessage):
    """A fault message with its urgency tag and fix path.

    Rejected when any field is missing or empty, when an unknown field is
    present, when tag or fix_path is not an allowed value, or when the fix
    path does not belong to the tag.
    """

    tag: UrgencyTag
    fix_path: FixPath

    @model_validator(mode="after")
    def _fix_path_matches_tag(self) -> "TriagedFault":
        allowed = ALLOWED_FIX_PATHS[self.tag]
        if self.fix_path not in allowed:
            names = ", ".join(sorted(p.value for p in allowed))
            raise ValueError(
                f"fix_path {self.fix_path.value!r} is not allowed for tag "
                f"{self.tag.value!r}; allowed: {names}"
            )
        return self
