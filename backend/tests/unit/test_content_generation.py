"""Content generation with a fake LLM (no network). Covers 29-hook scoring, JSON repair,
retries, and QC rules against invented numbers."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.hooks_library.catalog import HOOKS
from app.hooks_library.scoring import HookCriteria, HookEvaluation, rank_hooks, weighted_score
from app.integrations.llm.base import LLMInvalidOutput, LLMResult, LLMRetryableError
from app.integrations.llm.structured import extract_json, generate_structured
from app.services.content_generation import (
    HookScoringOutput,
    PostBrief,
    PostDraft,
    generate_post,
    quality_check,
)


def _scores(authentic_key: str = "problem") -> dict:
    evals = []
    for h in HOOKS:
        top = h.key == authentic_key
        v = 90 if top else 50
        evals.append({
            "hook_key": h.key,
            "criteria": {k: v for k in ("audience_relevance", "topic_relevance", "clarity",
                                        "curiosity", "authenticity", "promise_accuracy")},
            "hook_text": f"{h.name} line",
            "rationale": "r",
        })
    return {"evaluations": evals}


DRAFT = {
    "hook_text": "Dasturlashni o'rganishda eng katta muammo",
    "caption": "Dasturlashni o'rganishda eng katta muammo — izchillik.\n\nHar kuni 30 daqiqa yozing.\n\nSaqlab qo'ying!",
    "hashtags": ["#dasturlash", "#python"],
    "cta": "Saqlab qo'ying!",
    "alt_text": "Laptop",
    "image_prompt": "laptop with code",
}


class FakeLLM:
    name, model = "fake", "fake-1"

    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        self.prompts.append(user)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        text = r if isinstance(r, str) else json.dumps(r)
        return LLMResult(text=text, provider=self.name, model=self.model, input_tokens=10, output_tokens=5)


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


def test_catalog_has_29_unique_hooks() -> None:
    assert len(HOOKS) == 29
    assert [h.number for h in HOOKS] == list(range(1, 30))


def test_weighted_score_and_ranking_prefers_honesty_on_ties() -> None:
    def ev(key: str, auth: int) -> HookEvaluation:
        base = dict(audience_relevance=80, topic_relevance=80, clarity=80, curiosity=80,
                    authenticity=auth, promise_accuracy=80)
        return HookEvaluation(hook_key=key, criteria=HookCriteria(**base), hook_text="abc", rationale="")
    assert weighted_score(HookCriteria(audience_relevance=100, topic_relevance=100, clarity=100,
                                       curiosity=100, authenticity=100, promise_accuracy=100)) == 100
    ranked = rank_hooks([ev("a", 79), ev("b", 81)])
    assert ranked[0][0].hook_key == "b"


def test_extract_json_handles_fences_and_prose() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": 2} thanks') == {"a": 2}


def test_scoring_requires_all_29() -> None:
    data = _scores()
    data["evaluations"] = data["evaluations"][:28]
    with pytest.raises(ValueError):
        HookScoringOutput.model_validate(data)


def test_repair_loop_then_success() -> None:
    llm = FakeLLM(["not json", {"hook_text": "x"}, DRAFT])
    out = run(generate_structured(llm, schema=PostDraft, system="s", user="u", max_repairs=2))
    assert out.value.cta == "Saqlab qo'ying!"
    assert len(out.calls) == 3
    assert "previous answer was invalid" in llm.prompts[1]


def test_repair_limit_raises() -> None:
    llm = FakeLLM(["bad", "bad", "bad"])
    with pytest.raises(LLMInvalidOutput):
        run(generate_structured(llm, schema=PostDraft, system="s", user="u", max_repairs=2))


def test_retryable_error_backoff_then_success() -> None:
    llm = FakeLLM([LLMRetryableError("429", retry_after=0.01), DRAFT])
    out = run(generate_structured(llm, schema=PostDraft, system="s", user="u", base_delay=0.01))
    assert out.value.hook_text.startswith("Dasturlash")


def test_retry_limit_raises() -> None:
    llm = FakeLLM([LLMRetryableError("503", retry_after=0.01)] * 2)
    with pytest.raises(LLMRetryableError):
        run(generate_structured(llm, schema=PostDraft, system="s", user="u",
                                max_retries=1, base_delay=0.01))


def test_generate_post_end_to_end() -> None:
    llm = FakeLLM([_scores("problem"), DRAFT])
    brief = PostBrief(topic="Dasturlashni o'rganish", facts=["Har kuni 30 daqiqa yetarli"])
    result = run(generate_post(llm, brief))
    assert result.selected_hook_key == "problem"
    assert [h["rank"] for h in result.top_hooks] == [1, 2, 3]
    assert result.top_hooks[0]["score"] == 90
    assert result.input_tokens == 20 and result.output_tokens == 10
    assert "29" in llm.prompts[0] and "statistics" in llm.prompts[0]


def test_qc_flags_invented_numbers_and_banned_topics() -> None:
    brief = PostBrief(topic="Kurs", banned_topics=["siyosat"])
    draft = PostDraft(**{**DRAFT, "caption": DRAFT["hook_text"] + " 95% talabalar ishga kirdi. siyosat haqida."})
    codes = {i.code for i in quality_check(brief, draft)}
    assert {"UNVERIFIED_NUMBER", "BANNED_TOPIC"} <= codes


def test_qc_allows_numbers_from_facts() -> None:
    brief = PostBrief(topic="Kurs", facts=["Kurs 95% amaliyot"])
    draft = PostDraft(**{**DRAFT, "caption": DRAFT["hook_text"] + " Kursimiz 95% amaliyotdan iborat."})
    assert "UNVERIFIED_NUMBER" not in {i.code for i in quality_check(brief, draft)}


def test_hashtag_rules() -> None:
    with pytest.raises(ValueError):
        PostDraft(**{**DRAFT, "hashtags": ["no hash"]})
    with pytest.raises(ValueError):
        PostDraft(**{**DRAFT, "hashtags": [f"#t{i}" for i in range(31)]})
