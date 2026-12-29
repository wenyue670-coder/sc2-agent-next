"""V1 no_think intent router (ADR-0005).

M7 skeleton: FastRuleTable + NoThinkLLMParser + PatchValidator.
The LLM parser is intentionally strict: single JSON patch, no reasoning, no
free text.  In V1 the actual LLM call is injected through ``LLMClient``; the
parser still validates the structured output locally.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .command_guards import llm_skill_refusal, train_fallback_result
from .intent_heuristics import (
    is_negated,
    is_plain_chat,
    is_situation_report,
    is_strategy_question,
    looks_like_command,
)
from .local_commands import clarify, complete_order, normalized, preview_sequence, requires_clarification, special
from .skills import SkillLibrary

logger = logging.getLogger(__name__)

_NO_THINK_PROMPT = """\
You are a strict intent router. Output ONLY one JSON object, no prose, no code fences.
The JSON must be a flow patch with an "op" field. Supported ops:
create_group, set_group_composition, refill_group, split_group, release_group,
attach_strategy, switch_strategy, detach_strategy, pause_strategy, resume_strategy,
set_param, insert_production, remove_production, set_production_order.

Field rules:
- For set_param, use exactly this shape:
  {"op": "set_param", "instance_id": "main", "path": "min_marines", "value": 8}
- Use "path", never "param".
- For pause_strategy/resume_strategy/detach_strategy, include "instance_id".
- Do not add markdown, explanations, or extra fields.

User message: {message}
"""


@runtime_checkable
class LLMClient(Protocol):
    def complete(self, prompt: str) -> str: ...


class NoThinkLLMParser:
    """Parse a strict JSON patch produced by a no-think LLM call."""

    def __init__(self, llm_client: LLMClient | None = None, default_instance_id: str = "main"):
        self.llm_client = llm_client
        self.default_instance_id = default_instance_id

    def parse(self, raw: str) -> dict[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"NoThinkLLMParser: invalid JSON patch: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("NoThinkLLMParser: patch must be a JSON object")
        if "op" not in data:
            raise ValueError("NoThinkLLMParser: patch missing 'op'")
        return self._normalize_patch(data)

    def _normalize_patch(self, data: dict[str, Any]) -> dict[str, Any]:
        """Tolerate common LLM aliases and fill default instance/group ids."""
        if data.get("op") == "set_param":
            if "path" not in data and "param" in data:
                data["path"] = data.pop("param")
            data.setdefault("instance_id", self.default_instance_id)
        if data.get("op") in {"pause_strategy", "resume_strategy", "detach_strategy"}:
            data.setdefault("instance_id", self.default_instance_id)
        return data

    def parse_message(self, message: str) -> dict[str, Any]:
        """Try direct JSON, then simple Chinese rules, then the LLM client."""
        stripped = message.strip()
        if stripped.startswith("{") or stripped.startswith("```"):
            return self.parse(stripped)
        simple = self._parse_simple_chinese(stripped)
        if simple is not None:
            return simple
        return self.parse_with_llm(message)

    def parse_with_llm(self, message: str) -> dict[str, Any]:
        """Force LLM inference, bypassing local simple Chinese rules."""
        if self.llm_client is None:
            raise ValueError("NoThinkLLMParser: no LLM client configured")
        prompt = _NO_THINK_PROMPT.replace("{message}", message)
        raw = self.llm_client.complete(prompt)
        return self.parse(raw)

    def _parse_simple_chinese(self, message: str) -> dict[str, Any] | None:
        """Deterministic fallback for common Chinese parameter-change commands."""
        # 把 X 改成/设为/调整到 N
        m = re.search(r"把\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:改成|设为|调整为|调到|设为)\s*(\d+)", message)
        if m:
            return {
                "op": "set_param",
                "instance_id": self.default_instance_id,
                "path": m.group(1),
                "value": int(m.group(2)),
            }
        # X 改成/设为 N
        m = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:改成|设为|调整为|调到)\s*(\d+)", message)
        if m:
            return {
                "op": "set_param",
                "instance_id": self.default_instance_id,
                "path": m.group(1),
                "value": int(m.group(2)),
            }
        return None


@dataclass(slots=True)
class PatchValidator:
    """Validates that a proposed flow patch is structurally legal (spec-005)."""

    _REQUIRED_FIELDS: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: {
            "create_group": ("group_id",),
            "set_group_composition": ("group_id", "composition"),
            "refill_group": ("group_id",),
            "split_group": ("source_group_id", "children"),
            "release_group": ("group_id",),
            "attach_strategy": ("instance_id", "strategy_ref", "bindings"),
            "switch_strategy": ("instance_id", "strategy_ref", "params"),
            "detach_strategy": ("instance_id",),
            "pause_strategy": ("instance_id",),
            "resume_strategy": ("instance_id",),
            "set_param": ("instance_id", "path", "value"),
            "insert_production": ("instance_id", "module_ref"),
            "remove_production": ("instance_id",),
            "set_production_order": ("order",),
        },
        init=False,
        repr=False,
    )

    def validate(self, patch: dict[str, Any], assembly: Any = None) -> list[str]:
        errors: list[str] = []
        op = patch.get("op")
        if op not in self._REQUIRED_FIELDS:
            errors.append(f"unknown patch op {op!r}")
            return errors
        for field_name in self._REQUIRED_FIELDS[op]:
            if field_name not in patch:
                errors.append(f"patch {op} missing required field {field_name!r}")
        return errors


class IntentRouter:
    """Mixed router: deterministic rule table first, LLM parser later (M7)."""

    def __init__(
        self,
        llm_parser: NoThinkLLMParser | None = None,
        default_instance_id: str = "main",
        default_group_id: str = "main_group",
        skills: SkillLibrary | None = None,
    ) -> None:
        self.validator = PatchValidator()
        self.llm_parser = llm_parser or NoThinkLLMParser(default_instance_id=default_instance_id)
        self.default_instance_id = default_instance_id
        self.default_group_id = default_group_id
        self.skills = skills or SkillLibrary()
        self._rules: dict[str, str] = {
            "look": "look",
            "start": "start",
            "stop": "stop",
            "dispatch": "dispatch_tactics",
            "clear": "clear_tactics",
            "read_flow": "read_flow",
            "validate_flow": "validate_flow",
            "simulate_flow": "simulate_flow",
            "commit_flow": "commit_flow",
        }

    def _looks_like_command(self, text: str) -> bool:
        """Heuristic lives in agent.intent_heuristics (pure function)."""
        return looks_like_command(text)

    def _is_situation_report(self, text: str) -> bool:
        """Heuristic lives in agent.intent_heuristics (pure function)."""
        return is_situation_report(text)

    def _is_strategy_question(self, text: str) -> bool:
        """Heuristic lives in agent.intent_heuristics (pure function)."""
        return is_strategy_question(text)

    def _is_plain_chat(self, text: str) -> bool:
        """Heuristic lives in agent.intent_heuristics (pure function)."""
        return is_plain_chat(text)

    def _chat_reply(self, text: str) -> str:
        if any(k in text for k in ("你好", "您好", "hi", "hello", "嗨")):
            return "你好呀！我是 SC2 战术 Agent，可以聊星际战术、生产、微操、地图规划。"
        if any(k in text for k in ("谢谢", "感谢", "多谢")):
            return "不客气～有战术问题随时喊我。"
        if any(k in text for k in ("再见", "拜拜", "回见")):
            return "再见！需要时再叫我。"
        if any(k in text for k in ("天气", "下雨", "温度")):
            return "哈哈，我主要管星际战场，天气这种人间事不太懂。"
        if any(k in text for k in ("笑话", "讲个", "逗我")):
            return "星际笑话：为什么虫族不喜欢下雨？因为小狗会生锈。（并不）"
        if any(k in text for k in ("你是谁", "你叫什么", "介绍一下你自己")):
            return "我是你的 SC2 可编程战术 Agent，能帮你规划、生成战术、指挥微操。"
        if any(
            k in text
            for k in (
                "策略",
                "建议",
                "怎么打",
                "怎么玩",
                "怎么做",
                "怎么办",
                "如何",
                "下一步",
                "继续",
                "天梯",
                "地图",
                "开局",
                "流程",
                "对战",
                "难打",
                "难图",
                "运营",
                "打法",
                "战术",
            )
        ):
            return (
                "可以，先给你几个简单实用的思路：1) 前期先补农民/探路，别急着出门；"
                "2) 兵力成型前守住二矿；3) 一波前先看对手兵力，别 blind push；"
                "4) 想直接执行就说“前压”或“守家”，想生成脚本就说“生成战术：两船兵前压”。"
            )
        return "这个话题我先记下了，不过我现在更擅长聊 SC2 战术/生产/微操。你可以试试：生成战术：追猎打带跑"

    def _llm_chat_reply(self, text: str, situation: str = "") -> str:
        if self.llm_parser.llm_client is None:
            return self._chat_reply(text)
        # Fast local replies for simple social chat; avoid a slow LLM round-trip.
        if any(
            k in text
            for k in (
                "你好",
                "您好",
                "hi",
                "hello",
                "嗨",
                "谢谢",
                "感谢",
                "再见",
                "拜拜",
                "天气",
                "笑话",
                "你是谁",
                "你叫什么",
                "介绍一下你自己",
            )
        ):
            return self._chat_reply(text)
        prompt = (
            "You are a concise StarCraft II strategy assistant. Reply in Chinese in 3-5 short sentences. "
            "Give advice only. Never claim to have executed commands. Do not output JSON. "
            "Cite relevant observed numbers, explain the bottleneck and give the next action and its condition. "
            "Last sightings are historical. Do not assume enemy absence or infer hidden units. "
            f"Observation (unknown facts must not be invented): {situation or 'not available'}\n"
            "If the user asks for simple tactics/strategy, give practical advice and mention concrete commands the user can say. "
            "Only suggest natural Chinese phrases such as 造两个枪兵 or 补人口, never internal skill names or code. "
            "Respect the current race. Do not recommend a new tactical order based on past dialogue alone.\n"
            f"User said: {text}\nReply:"
        )
        try:
            reply = self.llm_parser.llm_client.complete(prompt).strip()
            return reply if reply else self._chat_reply(text)
        except Exception:
            # Degrading to the local reply is correct, but doing it *silently* is not:
            # a transient API failure then looks exactly like "the bot has nothing to say".
            # The red line is "degrade and warn", so warn.
            logger.warning("LLM chat reply failed; falling back to the local reply", exc_info=True)
            return self._chat_reply(text)

    # 否定判断已随 is_negated 搬到 agent/intent_heuristics.py（NEGATIONS 常量也在那边）。

    # Asking what a command means, or when to use it, is not issuing it.
    _CONCEPT_QUESTIONS: tuple[str, ...] = (
        "是什么",
        "什么意思",
        "啥意思",
        "为什么",
        "为啥",
        "怎么理解",
        "什么时候",
        "何时",
        "的时机",
        "该不该",
        "要不要",
        "有没有必要",
        "值不值得",
        "好不好",
        "行不行",
        "教我",
        "讲讲",
        "说说",
        "介绍一下",
        "科普",
    )

    def _is_negated(self, text: str, keyword: str) -> bool:
        """Delegated to agent.intent_heuristics.is_negated (pure function)."""
        return is_negated(text, keyword)

    def _quick_command(self, text: str, raw: str) -> dict[str, Any] | None:
        found = self.skills.match_with_skill(
            text,
            raw,
            instance_id=self.default_instance_id,
            group_id=self.default_group_id,
        )
        if found is None:
            return None
        skill, result = found
        keyword = skill.matched_keyword(text) or ""

        if any(marker in text for marker in self._CONCEPT_QUESTIONS):
            # The skill catalog already documents itself; answering from it is both
            # accurate and available without an LLM.
            return {
                "action": "chat",
                "raw": raw,
                "reply": (
                    f"「{skill.name_zh}」：{skill.description}。"
                    f"想现在执行的话，直接说「{skill.name_zh.split(chr(47))[0]}」就行。"
                ),
            }

        if self._is_negated(text, keyword):
            return {
                "action": "chat",
                "raw": raw,
                "reply": f"好的，不执行「{skill.name_zh}」。需要的时候再告诉我。",
            }

        if not complete_order(text, skill, result):
            return clarify(raw)
        return result

    def _llm_select_skill(self, message: str, text: str, situation: str = "") -> dict[str, Any] | None:
        """Let the API LLM choose a skill or chat when local rules do not match."""
        if self.llm_parser.llm_client is None:
            return None
        prompt = (
            "You are an intent selector for a StarCraft II agent. "
            "Return ONLY one JSON object, no prose. "
            'If the user is chatting or asking for advice, use {"intent": "chat", "reply": "简短中文回复"}. '
            'If the user wants an SC2 action, use {"intent": "skill", "skill": "skill_id"}. '
            "Pick the best skill id from this list; if none fits, use chat. Never claim an action was taken.\n"
            f"Observation for advice (fog of war applies): {situation or 'not available'}\n"
            f"Skills:\n{self.skills.describe()}\n\n"
            f"User: {message}\nJSON:"
        )
        try:
            raw = self.llm_parser.llm_client.complete(prompt).strip()
            if raw.startswith("```"):
                lines = raw.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                raw = "\n".join(lines).strip()
            if not raw:
                # 被截断的推理模型会返回空 content。以前这里 json.loads('') 抛异常，
                # except 里只记一条 warning 就回退——产品表现是"它跟你聊起了别的"。
                logger.warning("LLM returned empty content (likely truncated); telling the player instead")
                return {
                    "action": "chat",
                    "raw": message,
                    "reply": "这句我没解析出来（模型没给出可用回答，可能是被截断了）。换个说法试试，或者直接说「造兵营」这类短指令。",
                }
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None
            if data.get("intent") == "skill":
                if set(data) != {"intent", "skill"} or not isinstance(data.get("skill"), str):
                    return clarify(message)
                skill_id = data["skill"]
                skill = next((candidate for candidate in self.skills.skills if candidate.id == skill_id), None)
                if skill is not None:
                    refusal = llm_skill_refusal(skill, message, text, self._CONCEPT_QUESTIONS)
                    if refusal is not None:
                        return refusal
                result = self.skills.build(
                    skill_id,
                    message,
                    message,
                    instance_id=self.default_instance_id,
                    group_id=self.default_group_id,
                )
                if result is not None and skill is not None:
                    if result["action"] == "query_state":
                        return result
                    if requires_clarification(text) or result["action"] not in {
                        "flow_patch",
                        "runtime_op",
                        "tactics_apply",
                    }:
                        return clarify(message)
                    return {
                        "action": "preview",
                        "raw": message,
                        "candidate": result,
                        "skill": skill.id,
                        "reply": f"可能是「{skill.name_zh}」。尚未执行，请用明确的短指令确认。",
                    }
                return {
                    "action": "chat",
                    "raw": message,
                    "reply": "这个操作我明白了，但还缺一点信息：你想训练什么单位？可以说“训练枪兵”“训练追猎”或“train_unit 枪兵”。",
                }
            if data.get("intent") == "chat":
                reply = str(data.get("reply") or "").strip() or self._chat_reply(text)
                return {"action": "chat", "raw": message, "reply": reply}
        except Exception:
            logger.warning("LLM skill selection failed; falling back to local routing", exc_info=True)
            return None
        return None

    def sequence_candidates(self, message: str) -> dict[str, Any] | None:
        return preview_sequence(message.strip().lower(), message, self.default_instance_id, self._quick_command)

    def route(self, message: str, assembly: Any = None, *, situation: str = "", history: str = "") -> dict[str, Any]:
        text = message.strip().lower()
        stripped = message.strip()
        for keyword, action in self._rules.items():
            if text == keyword or text.startswith(keyword + " "):
                return {"action": action, "raw": message}
        # Direct JSON patches still go through the strict parser/validator.
        if stripped.startswith("{") or stripped.startswith("```"):
            try:
                patch = self.llm_parser.parse_message(message)
                errors = self.validator.validate(patch, assembly)
                if errors:
                    return {"action": "rejected", "raw": message, "errors": errors}
                return {"action": "rejected", "raw": message, "errors": ["请到策略编辑器提交结构化修改。"]}
            except ValueError as exc:
                return {"action": "unknown", "raw": message, "error": str(exc)}
        explicit = special(text, message, self.default_instance_id)
        if explicit is not None:
            return explicit
        preview = self.sequence_candidates(message)
        if preview:
            return preview
        if re.fullmatch(r"(?:帮我)?(?:战局分析|分析(?:一下)?(?:当前)?(?:战局|局势))[。？！!?]*", text):
            reply = self._llm_chat_reply(text, situation + history) if self.llm_parser.llm_client else situation
            return {"action": "chat", "raw": message, "reply": reply or "当前没有可分析的真实战局。"}
        followup = history and re.search(r"^(?:然后呢|那.+[吗呢?？]|为什么|接下来呢|具体说说|解释一下)", text)
        if followup or self._is_strategy_question(text) or self._is_situation_report(text):
            return {"action": "chat", "raw": message, "reply": self._llm_chat_reply(text, situation + history)}
        quick = self._quick_command(text, message)
        if quick is not None:
            return quick
        # Fast local replies for simple social chat; avoid an LLM round-trip.
        if any(
            k in text
            for k in (
                "你好",
                "您好",
                "hi",
                "hello",
                "嗨",
                "谢谢",
                "感谢",
                "再见",
                "拜拜",
                "天气",
                "笑话",
                "你是谁",
                "你叫什么",
                "介绍一下你自己",
            )
        ):
            return {"action": "chat", "raw": message, "reply": self._llm_chat_reply(text, situation + history)}
        # Bare 造兵/出兵 still need the same negative and question guards.
        for keyword in ("造兵", "出兵"):
            if keyword in text:
                if (
                    normalized(text) != keyword
                    and not is_negated(text, keyword)
                    and not any(marker in text for marker in self._CONCEPT_QUESTIONS)
                ):
                    return clarify(message)
                return train_fallback_result(keyword, text, message, self._CONCEPT_QUESTIONS)
        # 训练 alone stays a question: it covers workers too, so guessing could spend the
        # player's minerals on the wrong thing.
        if "训练" in text:
            return {
                "action": "chat",
                "raw": message,
                "reply": "你想训练什么单位？可以说“训练枪兵”“训练追猎”“造农民”或“train_unit 枪兵”。",
            }
        selected = self._llm_select_skill(message, text, situation)
        if selected is not None:
            return selected
        return {"action": "chat", "raw": message, "reply": self._llm_chat_reply(text, situation + history)}
