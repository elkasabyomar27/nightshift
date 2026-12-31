"""The comparison of a real model with the built-in rules, tried here with a stand-in."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nightshift.ai.client import Message, ModelError
from nightshift.evaluation import ai_check
from nightshift.evaluation.ai_check import Budget, OutOfBudget, compare, is_right, pick


class Canned:
    name = "Stand-in"

    def __init__(self, *answers: Message | Exception) -> None:
        self.answers = list(answers)
        self.asked = 0

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_budget_stops_at_the_limit() -> None:
    model = Canned(*({"content": "ok"} for _ in range(5)))
    budget = Budget(model, limit=2, pause=0)
    budget.reply([], [])
    budget.reply([], [])
    with pytest.raises(OutOfBudget):
        budget.reply([], [])
    assert model.asked == 2


def test_budget_never_asks_again_after_a_rate_limit() -> None:
    model = Canned(ModelError("Gemini answered 429"), {"content": "ok"})
    budget = Budget(model, limit=9, pause=0)
    for _ in range(2):
        with pytest.raises(ModelError):
            budget.reply([], [])
    assert model.asked == 1
    assert budget.spent


def test_the_right_answer_for_an_unlisted_fault_is_unknown() -> None:
    assert is_right("novel", [("cart", "clock_skew")], "cart", "unknown")
    assert not is_right("novel", [("cart", "clock_skew")], "cart", "bad_config")
    assert is_right("single", [("cart", "bad_config")], "cart", "bad_config")
    assert not is_right("single", [("cart", "bad_config")], "cart", "unknown")


def test_cases_are_fixed_and_on_their_own_seeds() -> None:
    first, second = pick(), pick()
    assert [s.id for s in first] == [s.id for s in second]
    assert all(12_000_000 <= s.settings.seed < 13_000_000 for s in first)


def test_only_answers_written_by_the_model_are_compared() -> None:
    def row(author: str, rules: bool, model: bool) -> dict[str, Any]:
        return {"set": "ordinary", "author": author, "rules_right": rules, "model_right": model}

    rows = [row("AI model", True, False), row("AI model", False, True), row("AI model", True, True),
            row("built-in rules", True, True)]  # fmt: skip
    result = compare(rows)["all"]
    assert result == {"asked": 4, "answered": 3, "rules_right": 2, "model_right": 2,
                      "corrected": 1, "broken": 1}  # fmt: skip
    json.dumps(result)


def test_a_full_run_with_a_stand_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Everything but the network: cases, answers, the limit and the saved file."""
    text = json.dumps({"component": "cart", "cause": "unknown", "reasoning": "x", "evidence_ids": []})
    model = Canned(*({"content": text} for _ in range(2)))
    monkeypatch.setattr(ai_check, "find_model", lambda env: model)
    monkeypatch.setattr(ai_check, "SEARCH", 0)
    monkeypatch.setattr(ai_check, "ORDINARY", ("slow_query", "bad_deploy", "clock_skew"))
    out = tmp_path / "ai.json"
    monkeypatch.setattr("sys.argv", ["ai_check", "--limit", "2", "--out", str(out)])
    monkeypatch.setattr(ai_check.time, "sleep", lambda _: None)
    ai_check.main()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["requests"] == 2 and saved["stopped_early"]
    assert saved["counts"]["all"]["answered"] == 2
