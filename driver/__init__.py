"""driver: thin SC2 adapter implementing GamePort.

The resident service mode lives in ``core.game_service`` (ADR-0034), not here: its child
process constructs a LivePipeline, and driver may only depend on ``game`` (ADR-0001).
"""

from .command_policy import CommandPolicy, CommandPolicyEntry
from .game_port import Sc2GamePort
from .real_game_port import RealSc2GamePort, probe_environment
from .sc2_mapping import convert_bot_state, convert_observation, resolve_command

__all__ = [
    "CommandPolicy",
    "CommandPolicyEntry",
    "Sc2GamePort",
    "RealSc2GamePort",
    "probe_environment",
    "convert_observation",
    "convert_bot_state",
    "resolve_command",
]
