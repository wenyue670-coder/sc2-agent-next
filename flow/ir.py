"""FlowIR runtime representation (spec-004)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class BranchIR:
    branch_id: str
    when: dict[str, Any] | None
    do: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {"branch_id": self.branch_id, "when": self.when, "do": self.do}


@dataclass(slots=True)
class StepIR:
    step_id: str
    locals: dict[str, Any]
    branches: list[BranchIR]
    progress: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "locals": self.locals,
            "progress": self.progress,
            "branches": [b.to_dict() for b in self.branches],
        }


@dataclass(slots=True)
class FlowIR:
    flowir_schema_version: int = 1
    ir_hash: str = ""
    compiled_at_seq: int = 0
    source: dict[str, Any] = field(default_factory=dict)
    bindings: dict[str, str | None] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    group_slots: list[dict[str, Any]] = field(default_factory=list)
    initial_step: str = ""
    steps: list[StepIR] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    on_exit: str = "keep_idle"
    loop_limits: dict[str, int] = field(default_factory=lambda: {"max_step_transitions": 100})

    def to_dict(self) -> dict[str, Any]:
        return {
            "flowir_schema_version": self.flowir_schema_version,
            "ir_hash": self.ir_hash,
            "compiled_at_seq": self.compiled_at_seq,
            "source": self.source,
            "bindings": self.bindings,
            "params": self.params,
            "group_slots": self.group_slots,
            "initial_step": self.initial_step,
            "steps": [s.to_dict() for s in self.steps],
            "edges": self.edges,
            "on_exit": self.on_exit,
            "loop_limits": self.loop_limits,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FlowIR:
        steps = [
            StepIR(
                step_id=s["step_id"],
                locals=s.get("locals", {}),
                progress=s.get("progress"),
                branches=[
                    BranchIR(branch_id=b["branch_id"], when=b.get("when"), do=list(b.get("do", [])))
                    for b in s.get("branches", [])
                ],
            )
            for s in data.get("steps", [])
        ]
        return cls(
            flowir_schema_version=data.get("flowir_schema_version", 1),
            ir_hash=data.get("ir_hash", ""),
            compiled_at_seq=data.get("compiled_at_seq", 0),
            source=data.get("source", {}),
            bindings=data.get("bindings", {}),
            params=data.get("params", {}),
            group_slots=data.get("group_slots", []),
            initial_step=data.get("initial_step", ""),
            steps=steps,
            edges=data.get("edges", []),
            on_exit=data.get("on_exit", "keep_idle"),
            loop_limits=data.get("loop_limits", {"max_step_transitions": 100}),
        )


def canonical_json(obj: Any) -> str:
    """稳定的 JSON 表示：键排序、紧凑分隔、保留中文——供哈希与缓存键使用。"""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_ir_hash(ir: FlowIR) -> str:
    """编译产物的内容哈希；同内容必同哈希，与字段顺序无关。"""
    data = ir.to_dict()
    data.pop("ir_hash", None)
    return "sha256:" + hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()
