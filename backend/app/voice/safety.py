"""Deterministic gas / carbon monoxide detection (decision D7).

Runs on what the caller says, before and independently of the LLM, so safety never
depends on model judgement. Deliberately errs towards escalating: a false alarm costs a
few seconds of safety advice; a miss could cost a life. Only explicit, nearby negation
("there's no smell of gas") suppresses a match.
"""

import re
from enum import StrEnum


class Hazard(StrEnum):
    GAS_SMELL = "gas_smell"
    CARBON_MONOXIDE = "carbon_monoxide"


_GAS = [
    r"\b(?:smell(?:s|ing|ed)?|smelt)\s+(?:of\s+|like\s+)?(?:a\s+)?gas\b",
    r"\bgas\s+(?:smell|leak|leaking|escape|escaping|odou?r)s?\b",
    r"\bleak(?:s|ing|ed)?\s+(?:of\s+)?gas\b",
    r"\bgas\s+(?:is|was)\s+(?:leaking|escaping)\b",
    r"\bsmells?\s+(?:really\s+|quite\s+|very\s+)?(?:gassy|of\s+rotten\s+eggs)\b",
    r"\brotten\s+eggs?\s+smell\b",
]

_CO = [
    r"\bcarbon\s*monoxide\b",
    r"\bco2?\s+(?:alarm|detector|monitor|sensor|alert)s?\b",
    r"\b(?:alarm|detector|monitor|sensor)s?\s+(?:is\s+|keeps\s+|has\s+|went\s+|going\s+)?"
    r"(?:beeping|going\s+off|sounding|went\s+off|gone\s+off)\b.{0,40}\bco2?\b",
]

# Symptoms of CO poisoning mentioned together with a fuel-burning appliance.
_SYMPTOM = r"\b(?:headaches?|dizzy|dizziness|light[\s-]?headed|nause(?:a|ous)|drowsy|faint)\b"
_APPLIANCE = r"\b(?:boiler|heater|fire|cooker|stove|appliance|flue|furnace)\b"

_NEGATION = re.compile(r"\b(?:no|not|don'?t|doesn'?t|can'?t|cannot|never|isn'?t|without)\b")

_GAS_RE = [re.compile(p) for p in _GAS]
_CO_RE = [re.compile(p) for p in _CO]
_SYMPTOM_RE = re.compile(_SYMPTOM)
_APPLIANCE_RE = re.compile(_APPLIANCE)


def _normalise(text: str) -> str:
    t = text.lower()
    t = t.replace(chr(0x2019), "'")  # curly apostrophe from speech-to-text
    t = re.sub(r"\bc\.?\s*o\.?(?=\s|$)", "co", t)  # "C.O." / "c o" -> "co"
    t = re.sub(r"carbon[\s-]+mon[oa]xide", "carbon monoxide", t)
    return re.sub(r"\s+", " ", t).strip()


def _negated(text: str, start: int) -> bool:
    """True if a negation word appears within the three words before the match."""
    before = text[:start].split()[-3:]
    return bool(_NEGATION.search(" ".join(before)))


def _matches(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(not _negated(text, m.start()) for p in patterns for m in p.finditer(text))


def detect_hazard(utterance: str) -> Hazard | None:
    """Classify one caller utterance. Carbon monoxide wins when both appear."""
    text = _normalise(utterance)
    if not text:
        return None
    if _matches(_CO_RE, text):
        return Hazard.CARBON_MONOXIDE
    if _SYMPTOM_RE.search(text) and _APPLIANCE_RE.search(text):
        return Hazard.CARBON_MONOXIDE
    if _matches(_GAS_RE, text):
        return Hazard.GAS_SMELL
    return None


SAFETY_OVERRIDE = (
    "SAFETY OVERRIDE. The caller has just described a possible {hazard}. Stop whatever you "
    "were doing. Give the safety advice now: {advice} Then call escalate_emergency with "
    "kind {kind}. No sales talk and no troubleshooting."
)
