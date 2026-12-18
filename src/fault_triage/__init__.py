"""Vehicle fault triage: urgency tags, fix paths and the rules that pick them."""

from .models import ALLOWED_FIX_PATHS, FaultMessage, FixPath, TriagedFault, UrgencyTag
from .rules import (
    ROUTINE_CODES,
    SAFETY_URGENT_CODES,
    SOON_CODES,
    triage,
)

__all__ = [
    "ALLOWED_FIX_PATHS",
    "FaultMessage",
    "FixPath",
    "ROUTINE_CODES",
    "SAFETY_URGENT_CODES",
    "SOON_CODES",
    "TriagedFault",
    "UrgencyTag",
    "triage",
]
