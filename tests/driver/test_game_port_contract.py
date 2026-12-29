"""The port contract is an interface, not a stub waiting to be replaced (ADR-0026).

AUDIT carried "Sc2GamePort 基类仍是 M0 stub" as an open deviation long after M8 shipped.
It was never going to be replaced - RealSc2GamePort implements it - so the wording made a
finished design look unfinished. These assertions keep it finished.
"""

from __future__ import annotations

import inspect

import pytest

from driver.game_port import Sc2GamePort
from driver.real_game_port import RealSc2GamePort

CONTRACT = ("start", "stop", "submit_intents", "events", "consume_events", "read")


def test_the_port_cannot_be_instantiated_directly() -> None:
    """An abstract port fails at construction; the old stub failed mid-game instead."""
    with pytest.raises(TypeError):
        Sc2GamePort()  # type: ignore[abstract]


def test_every_contract_method_is_abstract() -> None:
    missing = [name for name in CONTRACT if name not in Sc2GamePort.__abstractmethods__]
    assert missing == [], f"not abstract, so a subclass could silently skip them: {missing}"


def test_the_real_port_implements_the_whole_contract() -> None:
    for name in CONTRACT:
        own = RealSc2GamePort.__dict__.get(name)
        assert own is not None, f"RealSc2GamePort must define {name} itself"
        assert callable(own)
    assert not RealSc2GamePort.__abstractmethods__, "a leftover abstract method blocks construction"


def test_the_docstring_no_longer_claims_it_is_a_stub() -> None:
    """Documentation drift is treated as a defect in this project (SCOPE, 工程纪律).

    Asserted on the CLAIM, not on the words: the docstring is allowed to mention what it
    used to say, and a first draft of this test failed precisely because it forbade a
    phrase that appears in the explanation of why it changed.
    """
    doc = inspect.getdoc(Sc2GamePort) or ""
    first_line = doc.splitlines()[0] if doc else ""
    assert "stub" not in first_line.lower(), first_line
    assert "NotImplementedError until" not in doc, "that was the promise it no longer makes"
    assert "contract" in doc.lower()
