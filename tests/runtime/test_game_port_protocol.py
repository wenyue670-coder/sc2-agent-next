"""A2: GamePort is the surface LivePipeline consumes; every fake must satisfy it.

The pipeline used to be typed against ``RealSc2GamePort`` while calling four members that
were not in ``game.ports.GamePort`` at all (map_geometry, last_result, last_apply_errors,
consume_events).  A protocol that omits half of what the consumer reads cannot catch a
driver regression, and a fake that omits them cannot catch a pipeline regression.
"""

from __future__ import annotations

from game.ports import GamePort
from tests.support.fake_port import RecordingPort


def test_recording_port_satisfies_the_game_port_protocol() -> None:
    assert isinstance(RecordingPort(), GamePort)


def test_protocol_declares_every_member_the_pipeline_reads() -> None:
    annotations = getattr(GamePort, "__annotations__", {})
    for name in ("map_geometry", "last_result", "last_apply_errors"):
        assert name in annotations, f"{name} is read by LivePipeline but missing from GamePort"
    for name in ("start", "stop", "submit_intents", "events", "consume_events", "read"):
        assert hasattr(GamePort, name), name


def test_raw_state_payload_lives_in_the_read_only_view_layer() -> None:
    """The API/view layer must not reach into driver just to serialize a frame (A2)."""
    from view.state_payload import raw_state_to_payload

    assert callable(raw_state_to_payload)
