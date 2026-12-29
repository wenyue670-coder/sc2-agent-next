"""Command guards extracted from the router (ADR-0038).

Two paths used to execute refusals:

- the bare 造兵/出兵 fallback, which runs before the skill table;
- the LLM skill picker, which receives only a semantic skill id.

They live here as pure functions so the router stays small (module budget is a hard gate)
and the guards can be tested without constructing a router.
"""

from __future__ import annotations

from typing import Any

from .intent_heuristics import first_clause_has_negation, is_negated
from .skills import Skill

# Skills that change the running assembly (not just answer/chat).  When the LLM picks one
# semantically (no local keyword fired), a negation in the opening clause is a refusal.
_ASSEMBLY_CHANGING_SKILLS = frozenset({"tactics_apply", "tactics_generate", "tactics_edit"})


def train_fallback_result(
    keyword: str,
    text: str,
    message: str,
    concept_markers: tuple[str, ...],
) -> dict[str, Any]:
    """Resolve the bare 造兵/出兵 fallback: question -> chat, refusal -> chat, else order."""
    if any(marker in text for marker in concept_markers):
        return {
            "action": "chat",
            "raw": message,
            "reply": f"「{keyword}」是把当前种族的常规兵种训练出来。想现在执行的话，直接说「{keyword}」就行。",
        }
    if is_negated(text, keyword):
        return {"action": "chat", "raw": message, "reply": f"好的，不{keyword}。需要的时候再告诉我。"}
    return {
        "action": "runtime_op",
        "raw": message,
        "op_payload": {"op": "macro_command", "command": "train_unit", "type_ref": ""},
    }


def llm_skill_refusal(
    skill: Skill,
    message: str,
    text: str,
    concept_markers: tuple[str, ...],
) -> dict[str, Any] | None:
    """Return a chat refusal when the semantically-picked skill was actually refused/asked about."""
    keyword = skill.matched_keyword(text)
    if keyword is not None and is_negated(text, keyword):
        return {
            "action": "chat",
            "raw": message,
            "reply": f"好的，不执行「{skill.name_zh}」。需要的时候再告诉我。",
        }
    if keyword is None and skill.id in _ASSEMBLY_CHANGING_SKILLS and first_clause_has_negation(text):
        return {
            "action": "chat",
            "raw": message,
            "reply": "这句话像是在否定，我没有执行。要做什么请直接说。",
        }
    if any(marker in text for marker in concept_markers):
        return {
            "action": "chat",
            "raw": message,
            "reply": (
                f"「{skill.name_zh}」：{skill.description}。"
                f"想现在执行的话，直接说「{skill.name_zh.split(chr(47))[0]}」就行。"
            ),
        }
    return None
