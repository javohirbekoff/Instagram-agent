# 02 — Folder structure

Monorepo. Har bir Railway servisi shu repo'dan, o'z start command'i bilan ishga tushadi.

```
xasan-ai-social-manager/
├── .gitignore
├── .env.example
├── .python-version                 # 3.12
├── README.md
├── docs/                           # PHASE 1 hujjatlari + PROGRESS.md
├── .github/workflows/              # GitHub Actions: backend-tests
│
├── backend/
│   ├── Dockerfile                  # python:3.12-slim + ffmpeg
│   ├── pyproject.toml              # dependency'lar (pinned)
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/
│   ├── app/
│   │   ├── main.py                 # FastAPI app factory, routerlar, middleware
│   │   ├── core/
│   │   │   ├── config.py           # Pydantic Settings (barcha env)
│   │   │   ├── logging.py          # JSON log + secret masking filter
│   │   │   ├── security.py         # sessiya, CSRF, RBAC dependency'lar
│   │   │   ├── crypto.py           # MultiFernet encrypt/decrypt
│   │   │   ├── errors.py           # AppError ierarxiyasi + handlerlar
│   │   │   ├── rate_limit.py       # Redis sliding window
│   │   │   ├── locks.py            # Redis distributed lock
│   │   │   └── timeutil.py         # Asia/Tashkent <-> UTC
│   │   ├── db/
│   │   │   ├── base.py             # DeclarativeBase, mixinlar (UUID PK, timestamps)
│   │   │   ├── session.py          # async engine (API) + sync engine (worker), pooling
│   │   │   └── types.py            # EncryptedBytes va h.k.
│   │   ├── models/                 # SQLAlchemy modellari (03-database-schema.md)
│   │   │   ├── user.py  admin.py  instagram.py  brand.py  strategy.py
│   │   │   ├── agent.py  plan.py  content.py  hook.py  media.py
│   │   │   ├── publishing.py  insight.py  competitor.py
│   │   │   └── system.py           # ActivityLog, Notification, APIUsage, CostRecord, SystemSetting, AuditEvent
│   │   ├── schemas/                # Pydantic v2 request/response
│   │   ├── api/
│   │   │   ├── deps.py
│   │   │   └── v1/
│   │   │       ├── router.py
│   │   │       ├── auth.py  admin.py  instagram.py  agents.py  tasks.py
│   │   │       ├── strategy.py  content.py  calendar.py  publisher.py
│   │   │       ├── analytics.py  hooks.py  media.py  competitors.py
│   │   │       ├── settings.py  logs.py  notifications.py  health.py
│   │   ├── services/               # biznes logika (routerlar va tasklar shuni chaqiradi)
│   │   │   ├── auth_service.py  daily_plan_service.py  content_service.py
│   │   │   ├── scheduling_service.py  analytics_service.py  cost_service.py
│   │   │   └── media_validation.py # IG format/hajm/aspect qoidalari
│   │   ├── integrations/           # har tashqi tizim uchun alohida adapter
│   │   │   ├── google_oauth.py
│   │   │   ├── anthropic_client.py # JSON output, retry, usage/cost
│   │   │   ├── meta/
│   │   │   │   ├── oauth.py        # Business Login for Instagram (+ ixtiyoriy Facebook Login)
│   │   │   │   ├── client.py       # versiyalangan Graph klient, xato klassifikatsiyasi
│   │   │   │   ├── publishing.py
│   │   │   │   ├── insights.py
│   │   │   │   ├── comments.py
│   │   │   │   ├── business_discovery.py
│   │   │   │   └── webhooks.py     # X-Hub-Signature-256
│   │   │   ├── storage.py          # S3-compatible
│   │   │   ├── image/              # base.py (Protocol) + provider'lar; kalit yo'q → "not_connected"
│   │   │   └── video/              # base.py (Protocol) + provider'lar
│   │   ├── media/
│   │   │   └── ffmpeg.py           # trim, aspect, subtitles, audio mix, compress, cover
│   │   ├── agents/
│   │   │   ├── base.py             # BaseAgent: prompt, schemas, budget, logging
│   │   │   ├── registry.py
│   │   │   ├── orchestrator.py     # deterministik state machine
│   │   │   ├── prompts/            # har agent system prompt'i (versiyalangan .md)
│   │   │   └── specialists/        # 15 ta mutaxassis agent
│   │   ├── hooks_library/
│   │   │   ├── catalog.py          # 29 hook ta'rifi (seed)
│   │   │   └── scoring.py          # 6 mezon → 0–100
│   │   ├── workers/
│   │   │   ├── celery_app.py       # konfiguratsiya, queue routing, beat schedule
│   │   │   ├── tasks_ai.py  tasks_media.py  tasks_publish.py  tasks_insights.py
│   │   │   ├── dispatcher.py       # due post'larni SKIP LOCKED bilan olish
│   │   │   └── maintenance.py      # token refresh, stuck job recovery
│   │   └── seeds/                  # agentlar, 29 hook, default settings
│   └── tests/
│       ├── conftest.py             # test DB, Redis, mock'lar
│       ├── unit/  integration/  migrations/
│       └── fixtures/               # Meta/Claude mock javoblari
│
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── next.config.ts              # output: standalone, /api/* rewrite → backend
    ├── tailwind / postcss config
    ├── components.json             # shadcn/ui
    ├── src/
    │   ├── app/
    │   │   ├── login/
    │   │   └── (dashboard)/
    │   │       ├── page.tsx                       # 1. Dashboard
    │   │       ├── agents/  instagram/  strategy/  planner/
    │   │       ├── studio/  calendar/  hooks/  analytics/
    │   │       ├── competitors/  media/  brand/  ai-settings/
    │   │       ├── automation/  logs/  security/  costs/
    │   │       └── integrations/  health/         # 19 ta sahifa
    │   ├── components/
    │   │   ├── ui/            # shadcn
    │   │   ├── layout/        # sidebar, topbar, theme toggle
    │   │   └── states/        # Loading / Empty / Error
    │   ├── lib/               # api client (fetch + CSRF), query keys, formatters
    │   └── types/             # OpenAPI'dan generatsiya qilingan tiplar
    └── tests/                 # Vitest + Testing Library, Playwright (smoke)
```

Qoidalar:
- `api/` → `services/` → `integrations/` | `models/`. Teskari import yo'q (circular import oldini olish).
- `agents/` faqat `services/` va `integrations/anthropic_client` orqali ishlaydi; Meta'ga yozish faqat `workers/tasks_publish.py → integrations/meta/publishing.py`.
- Frontend tiplari backend OpenAPI sxemasidan generatsiya qilinadi (`openapi-typescript`), qo'lda takrorlanmaydi.
