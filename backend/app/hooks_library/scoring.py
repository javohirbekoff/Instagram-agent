"""Hook scoring: six 0-100 criteria -> weighted 0-100 score; deterministic top-3 selection."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field

Score = Annotated[int, Field(ge=0, le=100)]

WEIGHTS = {
    "audience_relevance": 0.20,
    "topic_relevance": 0.20,
    "clarity": 0.15,
    "curiosity": 0.15,
    "authenticity": 0.15,
    "promise_accuracy": 0.15,
}


class HookCriteria(BaseModel):
    audience_relevance: Score
    topic_relevance: Score
    clarity: Score
    curiosity: Score
    authenticity: Score
    promise_accuracy: Score


class HookEvaluation(BaseModel):
    hook_key: str
    criteria: HookCriteria
    hook_text: str = Field(min_length=3, max_length=220)
    rationale: str = Field(max_length=600)


def weighted_score(c: HookCriteria) -> int:
    total = sum(getattr(c, k) * w for k, w in WEIGHTS.items())
    return max(0, min(100, round(total)))


def rank_hooks(evals: list[HookEvaluation]) -> list[tuple[HookEvaluation, int]]:
    """Sort by weighted score; ties broken by authenticity then promise accuracy (honesty first)."""
    scored = [(e, weighted_score(e.criteria)) for e in evals]
    return sorted(
        scored,
        key=lambda t: (t[1], t[0].criteria.authenticity, t[0].criteria.promise_accuracy),
        reverse=True,
    )
