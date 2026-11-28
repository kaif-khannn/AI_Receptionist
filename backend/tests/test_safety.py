"""Gas / carbon monoxide detection: a labelled phrase set. Misses here are safety bugs."""

import pytest

from app.voice.safety import Hazard, detect_hazard

GAS = [
    "I can smell gas in the kitchen",
    "there's a strong smell of gas",
    "it smells like gas near the meter",
    "I think we've got a gas leak",
    "gas is leaking from the pipe",
    "There's a gas smell when I turn the hob on",
    "I smelt gas this morning",
    "the house smells of rotten eggs",
    "Smelling gas upstairs",
    "it's leaking gas",
    "I'm not sure but I think I smell gas",
]

CO = [
    "my carbon monoxide alarm is going off",
    "The CO alarm keeps beeping",
    "c o detector went off",
    "C.O. alarm is sounding",
    "carbon-monoxide",
    "our co2 alarm went off by the boiler",
    "the alarm is beeping, I think it's the CO one",
    "we all have headaches since the boiler came on",
    "I feel dizzy when the gas fire is on",
    "I can smell gas and my carbon monoxide alarm is beeping",  # CO wins
]

SAFE = [
    "I'd like a boiler service",
    "how much is a new combi boiler",
    "my gas bill is really high",
    "are you Gas Safe registered",
    "there's no smell of gas, the boiler just won't fire up",
    "I can't smell gas or anything, it's just cold",
    "there isn't a gas leak, the pressure is low",
    "my radiators are cold",
    "the company called co-op told me to ring you",
    "I have a headache from all this paperwork",
    "",
]


@pytest.mark.parametrize("utterance", GAS)
def test_detects_gas(utterance: str) -> None:
    assert detect_hazard(utterance) == Hazard.GAS_SMELL


@pytest.mark.parametrize("utterance", CO)
def test_detects_carbon_monoxide(utterance: str) -> None:
    assert detect_hazard(utterance) == Hazard.CARBON_MONOXIDE


@pytest.mark.parametrize("utterance", SAFE)
def test_ignores_non_emergencies(utterance: str) -> None:
    assert detect_hazard(utterance) is None
