"""LLM 降级必须告警，产物必须真的能编译（项目红线：降级运行并告警）。

generate_strategy / edit_strategy 在 LLM 失败时会回退到模板或正则改参——这本身是设计。
问题是它此前一声不响（整个模块没有 logger），而且 edit_strategy 里那句
validate_strategy(edited) 的返回值被直接丢掉，等于没校验。
"""

from __future__ import annotations

import logging

import pytest

from tactics import edit_strategy, generate_strategy, generator, validate_strategy


class _FailingLLM:
    """Stands in for the OpenAI-compatible client when the call blows up."""

    def complete(self, prompt: str) -> str:
        raise RuntimeError("connection reset")


def test_generate_strategy_warns_when_the_llm_fails(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="tactics.generator"):
        spec = generate_strategy("枪兵打带跑", race="terran", llm_client=_FailingLLM())
    assert validate_strategy(spec) == [], "回退产物仍然要能编译"
    assert any("LLM" in record.getMessage() for record in caplog.records), caplog.text


def test_edit_strategy_warns_when_the_llm_fails(caplog: pytest.LogCaptureFixture) -> None:
    spec = generate_strategy("追猎拉扯", race="protoss")
    with caplog.at_level(logging.WARNING, logger="tactics.generator"):
        edited = edit_strategy("把 min_units 改成 8", spec, llm_client=_FailingLLM())
    assert edited.params["min_units"].default == 8
    assert any("LLM" in record.getMessage() for record in caplog.records), caplog.text


def test_edit_strategy_rejects_a_result_that_does_not_compile(monkeypatch: pytest.MonkeyPatch) -> None:
    """此前 validate_strategy 的返回值被丢掉：改坏了也照样 ok。"""
    spec = generate_strategy("追猎拉扯", race="protoss")
    broken = spec.model_copy(deep=True)
    broken.initial_step = "no_such_step"
    monkeypatch.setattr(generator, "_apply_simple_param_edit", lambda existing, description: broken)
    with pytest.raises(ValueError, match="compile"):
        edit_strategy("把 min_units 改成 8", spec)


def test_the_parameter_fallback_still_compiles() -> None:
    """守卫的守卫：正常回退路径不能被上面那条校验误伤。"""
    spec = generate_strategy("追猎拉扯", race="protoss")
    edited = edit_strategy("把 min_units 改成 8", spec)
    assert validate_strategy(edited) == []
