"""Generate one Instagram post draft (hook selection + caption + hashtags + CTA) and QC it.

Flow: LLM scores all 29 hooks -> we compute weighted scores ourselves -> top-3 -> LLM writes
the post with the best hook -> deterministic quality checks. Nothing here publishes.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from app.hooks_library.catalog import HOOKS, HOOKS_BY_KEY
from app.hooks_library.scoring import HookEvaluation, rank_hooks, weighted_score
from app.integrations.llm.base import LLMProvider, LLMResult
from app.integrations.llm.structured import generate_structured

IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30


class PostBrief(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    audience: str | None = Field(default=None, max_length=500)
    goal: str | None = Field(default=None, max_length=300)
    language: Literal["uz", "ru", "en"] = "uz"
    format: Literal["image_post", "carousel", "reel", "story"] = "image_post"
    facts: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=20)
    brand_voice: str | None = Field(default=None, max_length=1000)
    banned_topics: list[str] = Field(default_factory=list, max_length=50)
    cta_hint: str | None = Field(default=None, max_length=200)


class HookScoringOutput(BaseModel):
    evaluations: list[HookEvaluation] = Field(min_length=29, max_length=29)

    @field_validator("evaluations")
    @classmethod
    def _all_29_known(cls, v: list[HookEvaluation]) -> list[HookEvaluation]:
        keys = [e.hook_key for e in v]
        if set(keys) != set(HOOKS_BY_KEY) or len(keys) != 29:
            missing = sorted(set(HOOKS_BY_KEY) - set(keys))
            raise ValueError(f"Must evaluate each of the 29 hook keys exactly once; missing={missing}")
        return v


class PostDraft(BaseModel):
    hook_text: str = Field(min_length=3, max_length=220)
    caption: str = Field(min_length=20, max_length=IG_CAPTION_MAX)
    hashtags: list[Annotated[str, Field(pattern=r"^#[\w]{1,100}$")]] = Field(max_length=IG_HASHTAG_MAX)
    cta: str = Field(min_length=2, max_length=300)
    alt_text: str | None = Field(default=None, max_length=1000)
    image_prompt: str | None = Field(default=None, max_length=2000)
    # Short takeaways shown on the designed image / Reels scenes / Story (optional for old clients)
    key_points: list[Annotated[str, Field(min_length=3, max_length=160)]] = Field(
        default_factory=list, max_length=6)


class QCIssue(BaseModel):
    code: str
    message: str
    severity: Literal["error", "warning"]


class GeneratedPost(BaseModel):
    brief: PostBrief
    top_hooks: list[dict[str, object]]
    selected_hook_key: str
    draft: PostDraft
    qc_passed: bool
    qc_issues: list[QCIssue]
    provider: str
    model: str
    input_tokens: int
    output_tokens: int


LANG_NAMES = {"uz": "Uzbek (Latin script)", "ru": "Russian", "en": "English"}

SYSTEM_BASE = (
    "You are a senior Instagram marketing strategist and copywriter. You never invent statistics, "
    "testimonials, credentials, client counts or guarantees. If a claim needs a fact that is not "
    "in the brief's FACTS list, do not make the claim. Hooks must promise only what the post delivers."
)


def _brief_block(b: PostBrief) -> str:
    facts = "\n".join(f"- {f}" for f in b.facts) or "(none provided — do not use numbers or proof)"
    return (
        f"TOPIC: {b.topic}\nAUDIENCE: {b.audience or 'infer from topic'}\nGOAL: {b.goal or 'engagement'}\n"
        f"FORMAT: {b.format}\nLANGUAGE: {LANG_NAMES[b.language]}\n"
        f"BRAND VOICE: {b.brand_voice or 'friendly, expert, concise'}\n"
        f"BANNED TOPICS: {', '.join(b.banned_topics) or 'none'}\nFACTS:\n{facts}"
    )


def hook_scoring_prompt(b: PostBrief) -> str:
    catalog = "\n".join(
        f"- {h.key}: {h.name} — {h.description}" + (f" RULE: {h.risk_notes}" if h.risk_notes else "")
        for h in HOOKS
    )
    return (
        f"{_brief_block(b)}\n\nEvaluate EVERY one of these 29 hook types for this post. For each, "
        "write the best hook line in the target language and score 0-100 on: audience_relevance, "
        "topic_relevance, clarity, curiosity, authenticity, promise_accuracy. A hook that would need "
        "invented facts must get authenticity <= 20.\n\nHOOKS:\n" + catalog
    )


def post_prompt(b: PostBrief, hook: HookEvaluation) -> str:
    return (
        f"{_brief_block(b)}\n\nSELECTED HOOK ({hook.hook_key}): {hook.hook_text}\n\n"
        "Write the Instagram post. The caption must start with the hook line, be scannable "
        "(short paragraphs), end with the CTA, and stay under 2200 characters. Give 5-15 relevant "
        "hashtags (each starting with #, no spaces) and do NOT repeat them inside the caption. "
        "Give 3-4 key_points: the post's main takeaways as very short standalone lines (max 90 "
        "characters each, same language, no hashtags, no emojis) — they are printed on the image "
        "/ video scenes. Give alt_text describing the intended image and "
        "an image_prompt for an image generator (English). "
        f"CTA hint: {b.cta_hint or 'choose one fitting the goal'}."
    )


_NUMBER_CLAIM = re.compile(r"\d+(?:[.,]\d+)?\s*(%|x\b|marta|раз|million|mln|ming|тыс)", re.IGNORECASE)


def quality_check(brief: PostBrief, draft: PostDraft) -> list[QCIssue]:
    issues: list[QCIssue] = []
    if not draft.caption.lstrip().lower().startswith(draft.hook_text.strip().lower()[:20]):
        issues.append(QCIssue(code="HOOK_NOT_FIRST", severity="warning",
                              message="Caption does not open with the selected hook."))
    if len(draft.caption) + len(" ".join(draft.hashtags)) + 2 > IG_CAPTION_MAX:
        issues.append(QCIssue(code="CAPTION_TOO_LONG", severity="error",
                              message="Caption plus hashtags exceeds Instagram's 2200 characters."))
    if len({h.lower() for h in draft.hashtags}) != len(draft.hashtags):
        issues.append(QCIssue(code="DUPLICATE_HASHTAGS", severity="warning",
                              message="Duplicate hashtags."))
    text = f"{draft.hook_text}\n{draft.caption}".lower()
    for topic in brief.banned_topics:
        if topic.strip() and topic.strip().lower() in text:
            issues.append(QCIssue(code="BANNED_TOPIC", severity="error",
                                  message=f"Mentions banned topic: {topic}"))
    facts_blob = " ".join(brief.facts).lower()
    for m in _NUMBER_CLAIM.finditer(text):
        if m.group(0).lower() not in facts_blob:
            issues.append(QCIssue(code="UNVERIFIED_NUMBER", severity="error",
                                  message=f"Numeric claim '{m.group(0)}' is not in the provided facts."))
    return issues


async def generate_post(llm: LLMProvider, brief: PostBrief, *, max_tokens: int = 4000,
                        max_retries: int = 3) -> GeneratedPost:
    calls: list[LLMResult] = []
    scoring = await generate_structured(
        llm, schema=HookScoringOutput, system=SYSTEM_BASE, user=hook_scoring_prompt(brief),
        max_tokens=max_tokens, max_retries=max_retries,
    )
    calls += scoring.calls
    ranked = rank_hooks(scoring.value.evaluations)
    top3 = ranked[:3]
    best = top3[0][0]

    post = await generate_structured(
        llm, schema=PostDraft, system=SYSTEM_BASE, user=post_prompt(brief, best),
        max_tokens=max_tokens, max_retries=max_retries,
    )
    calls += post.calls
    issues = quality_check(brief, post.value)
    return GeneratedPost(
        brief=brief,
        top_hooks=[
            {"rank": i + 1, "hook_key": e.hook_key, "name": HOOKS_BY_KEY[e.hook_key].name,
             "score": s, "criteria": e.criteria.model_dump(), "hook_text": e.hook_text,
             "rationale": e.rationale}
            for i, (e, s) in enumerate(top3)
        ],
        selected_hook_key=best.hook_key,
        draft=post.value,
        qc_passed=not any(i.severity == "error" for i in issues),
        qc_issues=issues,
        provider=calls[-1].provider,
        model=calls[-1].model,
        input_tokens=sum(c.input_tokens for c in calls),
        output_tokens=sum(c.output_tokens for c in calls),
    )


__all__ = ["GeneratedPost", "PostBrief", "PostDraft", "generate_post", "quality_check",
           "weighted_score"]
