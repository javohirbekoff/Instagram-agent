from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import Csrf, DbDep, EffectiveSettingsDep, rate_limit, require_roles
from app.integrations.llm.registry import get_llm
from app.models import ActivityLog, User
from app.services.content_generation import GeneratedPost, PostBrief, generate_post

router = APIRouter(prefix="/content", tags=["content"])
Editor = Annotated[User, Depends(require_roles("super_admin", "admin", "editor"))]


@router.post(
    "/preview",
    response_model=GeneratedPost,
    dependencies=[Csrf, Depends(rate_limit("ai_generate", 10, 60))],
    summary="Generate a post draft (29-hook scoring + caption + QC). Does NOT publish.",
)
async def preview_post(brief: PostBrief, user: Editor, settings: EffectiveSettingsDep,
                       db: DbDep) -> GeneratedPost:
    llm = get_llm(settings)  # 503 PROVIDER_NOT_CONNECTED if no AI key configured
    result = await generate_post(
        llm, brief, max_tokens=settings.ai_max_output_tokens, max_retries=settings.ai_max_retries
    )
    db.add(ActivityLog(
        actor_type="agent", actor_id=str(user.id), action="draft_generated",
        entity_type="content_brief", level="info" if result.qc_passed else "warning",
        message=f"Post qoralamasi tayyorlandi: {brief.topic[:120]}"
                + ("" if result.qc_passed else " (sifat tekshiruvida xatolar bor)"),
        data={"provider": result.provider, "model": result.model,
              "tokens": result.input_tokens + result.output_tokens,
              "hook": result.selected_hook_key}))
    await db.commit()
    return result
