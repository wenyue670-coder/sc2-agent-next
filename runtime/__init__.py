"""runtime: coordination layer (allocation, execution, groups, session)."""

from .action_intent import action_to_intent
from .allocator import AllocationRequest, TaskAllocator
from .executor import FlowRuntimeExecutor
from .group_manager import GroupManager, GroupState
from .session import GameSessionController
from .unit_pool import UnitPool

__all__ = [
    "action_to_intent",
    "AllocationRequest",
    "TaskAllocator",
    "FlowRuntimeExecutor",
    "GroupManager",
    "GroupState",
    "GameSessionController",
    "UnitPool",
]
