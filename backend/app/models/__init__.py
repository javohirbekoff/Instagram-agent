"""Import every model so Base.metadata is complete (Alembic, tests)."""

from app.models.agent import Agent, AgentExecution, AgentTask
from app.models.brand import (
    AudienceSegment,
    BrandProfile,
    BrandVoice,
    ContentPillar,
    MarketingStrategy,
)
from app.models.content import (
    ContentItem,
    ContentVariant,
    DailyPlan,
    HookType,
    HookUsage,
    MediaAsset,
)
from app.models.engagement import EngagementReply
from app.models.instagram import InstagramAccount, OAuthCredential
from app.models.publishing import (
    Competitor,
    CompetitorSnapshot,
    InstagramInsight,
    PublishedPost,
    ScheduledPost,
)
from app.models.system import (
    ActivityLog,
    APIUsage,
    AuditEvent,
    CostRecord,
    MediaBlob,
    Notification,
    SystemSetting,
)
from app.models.user import AdminAccount, User

__all__ = [
    "APIUsage",
    "ActivityLog",
    "EngagementReply",
    "AdminAccount",
    "Agent",
    "AgentExecution",
    "AgentTask",
    "AudienceSegment",
    "AuditEvent",
    "BrandProfile",
    "BrandVoice",
    "Competitor",
    "CompetitorSnapshot",
    "ContentItem",
    "ContentPillar",
    "ContentVariant",
    "CostRecord",
    "DailyPlan",
    "HookType",
    "HookUsage",
    "InstagramAccount",
    "InstagramInsight",
    "MarketingStrategy",
    "MediaAsset",
    "Notification",
    "OAuthCredential",
    "PublishedPost",
    "ScheduledPost",
    "MediaBlob",
    "SystemSetting",
    "User",
]
