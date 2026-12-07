"""The 29 hook types (seed data for ``hook_types``). Standard library only."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HookDef:
    number: int
    key: str
    name: str
    description: str
    risk_notes: str | None = None


_FACT = "Use only verifiable facts supplied in the brief; never invent numbers or sources."
_PROOF = "Only real, provided proof (reviews, results, client counts). Never fabricate social proof."

HOOKS: tuple[HookDef, ...] = (
    HookDef(1, "curiosity", "Curiosity Hook", "Opens an information gap the content then closes."),
    HookDef(2, "shock", "Shock Hook", "A surprising, attention-grabbing opening that stays truthful.",
            "Must not be clickbait the content does not deliver."),
    HookDef(3, "problem", "Problem Hook", "Names a painful problem the audience recognises."),
    HookDef(4, "solution", "Solution Hook", "Leads with the outcome/solution the content teaches."),
    HookDef(5, "mistake", "Mistake Hook", "Points out a common mistake the audience makes."),
    HookDef(6, "secret", "Secret Hook", "Promises a little-known insight or method.",
            "The 'secret' must be genuinely non-obvious and delivered."),
    HookDef(7, "controversy", "Controversy Hook", "Challenges a popular belief in the niche.",
            "Avoid attacks on people or groups; argue ideas."),
    HookDef(8, "statistics", "Statistics Hook", "Opens with a striking statistic.", _FACT),
    HookDef(9, "storytelling", "Storytelling Hook", "Starts in the middle of a short story."),
    HookDef(10, "question", "Question Hook", "Asks the viewer a question they want answered."),
    HookDef(11, "challenge", "Challenge Hook", "Invites the audience to try something."),
    HookDef(12, "warning", "Warning Hook", "Warns about a risk or consequence.",
            "No fear-mongering; risks must be real."),
    HookDef(13, "fomo", "FOMO Hook", "Highlights what the viewer misses out on.",
            "No fake scarcity or fake deadlines."),
    HookDef(14, "benefit", "Benefit Hook", "States the concrete benefit up front."),
    HookDef(15, "comparison", "Comparison Hook", "Compares two options, approaches or results."),
    HookDef(16, "before_after", "Before and After Hook", "Shows a transformation contrast.",
            "Before/after must be real or clearly illustrative."),
    HookDef(17, "myth_busting", "Myth Busting Hook", "Debunks a widespread myth.", _FACT),
    HookDef(18, "tutorial", "Tutorial Hook", "Promises a quick how-to."),
    HookDef(19, "list", "List Hook", "Promises a numbered list (e.g. 5 tools)."),
    HookDef(20, "unexpected_fact", "Unexpected Fact Hook", "Opens with a surprising fact.", _FACT),
    HookDef(21, "social_proof", "Social Proof Hook", "Leverages real results or testimonials.", _PROOF),
    HookDef(22, "authority", "Authority Hook", "Leans on genuine expertise/credentials.",
            "Only credentials stated in the brand profile."),
    HookDef(23, "personal_experience", "Personal Experience Hook", "First-person lived experience.",
            "Only experiences provided by the brand owner."),
    HookDef(24, "relatable", "Relatable Hook", "A situation the audience instantly recognises."),
    HookDef(25, "negative", "Negative Hook", "Frames what NOT to do."),
    HookDef(26, "direct_address", "Direct Address Hook", "Speaks directly to a specific viewer."),
    HookDef(27, "transformation", "Transformation Hook", "Promises a journey from A to B.",
            "No guaranteed outcomes."),
    HookDef(28, "open_loop", "Open Loop Hook", "Teases something revealed later in the content."),
    HookDef(29, "strong_opinion", "Strong Opinion Hook", "States a bold, defensible opinion."),
)

HOOKS_BY_KEY = {h.key: h for h in HOOKS}
assert len(HOOKS) == 29 and len(HOOKS_BY_KEY) == 29  # noqa: S101 - import-time invariant
