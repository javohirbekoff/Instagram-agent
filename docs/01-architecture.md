# 01 — Arxitektura (PHASE 1)

> Holat: **PHASE 1 — loyiha hujjati**. Bu faylda hali kod yo'q; bu keyingi bosqichlar uchun bog'lovchi shartnoma.

## 1. Umumiy ko'rinish

XASAN AI SOCIAL MANAGER — bitta GitHub monorepo, Railway'da 4 ta mustaqil servis + 2 ta managed ma'lumotlar servisi.

```mermaid
flowchart LR
    subgraph Browser
        U[Admin brauzeri]
    end

    subgraph Railway
        FE["frontend<br/>Next.js (App Router)"]
        API["api<br/>FastAPI + Uvicorn"]
        WK["worker<br/>Celery worker + FFmpeg"]
        SCH["scheduler<br/>Celery Beat + Dispatcher"]
        PG[("PostgreSQL")]
        RD[("Redis")]
    end

    S3[("S3-compatible storage<br/>(public HTTPS media)")]
    GG[Google OAuth / OIDC]
    AN[Anthropic Claude API]
    META[Meta Instagram Platform API]
    IMG[Image provider adapter]
    VID[Video provider adapter]

    U -- HTTPS --> FE
    FE -- "/api/* proxy (same-origin)" --> API
    API --> PG
    API --> RD
    API -- OAuth code exchange --> GG
    API -- OAuth code exchange --> META
    API -- presigned upload --> S3
    SCH -- "due posts (SKIP LOCKED)" --> PG
    SCH -- enqueue --> RD
    WK -- consume --> RD
    WK --> PG
    WK --> AN
    WK --> IMG
    WK --> VID
    WK --> S3
    WK -- "container → status → publish" --> META
    META -- "image_url / video_url (public HTTPS)" --> S3
```

## 2. Servislar

| Servis | Vazifa | Start command (Phase 9 da yakuniy) | Health |
|---|---|---|---|
| `frontend` | Next.js dashboard, `/api/*` ni backend'ga proxy qiladi | `node server.js` (Next standalone) | `/` |
| `api` | REST API, Google OAuth, Instagram OAuth, Swagger | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers` | `/health`, `/ready` |
| `worker` | AI agentlar, media render (FFmpeg), Instagram publish, insights yig'ish | `celery -A app.workers.celery_app worker -Q ai,media,publish,insights,default` | Celery ping (Railway restart policy) |
| `scheduler` | Celery Beat: har 30 s da *publish dispatcher*, tokenlarni yangilash, insights jadvali | `celery -A app.workers.celery_app beat` | restart policy |
| PostgreSQL | Yagona "haqiqat manbai" (source of truth) | Railway plugin | — |
| Redis | Celery broker/result, distributed lock, rate-limit, sessiyalar | Railway plugin | — |

**Muhim qaror — cookie va domenlar:** Railway'da frontend va api turli domenlarda ishlaydi. Sessiya cookie'si cross-site bo'lib qolmasligi uchun brauzer faqat frontend domeniga murojaat qiladi, Next.js esa `/api/*` so'rovlarini ichki Railway tarmog'i orqali (`http://api.railway.internal:$PORT`) backend'ga uzatadi. Natija: `SameSite=Lax`, `HttpOnly`, `Secure` cookie, qat'iy CORS (aslida CORS umuman kerak bo'lmaydi).

## 3. Texnologik qarorlar

| Soha | Tanlov | Sabab |
|---|---|---|
| DB driver | `psycopg` (v3) — API'da async, worker'da sync | Bitta driver, async/sync aralashmaydi: FastAPI = `AsyncSession`, Celery task = `Session` |
| ORM / migratsiya | SQLAlchemy 2 + Alembic | Talab |
| Queue | Celery 5 + Redis | Retry, `acks_late`, ETA, queue routing tayyor |
| Scheduler | Celery Beat (statik jadval) + PostgreSQL-dagi `scheduled_posts` jadvali | Beat faqat "tick" beradi, qaysi post qachon chiqishi DB'da — restartda hech narsa yo'qolmaydi |
| Shifrlash | `cryptography` → `MultiFernet` (kalit rotatsiyasi bilan) | OAuth tokenlar va maxfiy sozlamalar uchun |
| Google login | Authorization Code + PKCE + `state` + `nonce`, `id_token` `google-auth` bilan tekshiriladi | OWASP / Google tavsiyasi |
| HTTP klient | `httpx` (timeout, retry wrapper bilan) | Barcha tashqi adapterlar uchun bitta uslub |
| Claude | rasmiy `anthropic` Python SDK | Structured output, usage maydonlari |
| Media | FFmpeg (worker Docker image ichida) | Trim, aspect ratio, subtitr, audio mix, siqish, cover |
| Storage | S3-compatible (Cloudflare R2, AWS S3, Railway Bucket va h.k.) — `boto3` | Meta media URL'ni o'zi yuklab oladi, shuning uchun public HTTPS kerak |
| Frontend | Next.js + TypeScript + Tailwind + shadcn/ui + Lucide + TanStack Query | Talab |

## 4. Instagram integratsiyasi — tasdiqlangan cheklovlar

Rasmiy hujjatlar bilan solishtirildi (batafsil: `06-meta-instagram.md`):

1. **Asosiy ulanish — Business Login for Instagram** (`graph.instagram.com`). Facebook Page talab qilmaydi. Scope'lar: `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_comments`, `instagram_business_manage_insights`.
2. **Raqobatchi tahlili (Business Discovery API) faqat "Instagram API with Facebook Login" orqali ishlaydi** — ya'ni Instagram akkaunt Facebook Page'ga bog'langan bo'lishi va ikkinchi (Facebook) OAuth ulanishi kerak. U ulanmagan bo'lsa, Competitors sahifasi "ulanmagan" holatini ochiq ko'rsatadi; scraping qilinmaydi.
3. **Interaktiv Story stikerlari (poll, quiz, question) API orqali qo'yilmaydi.** Agent bunday Story uchun vizual va matnni tayyorlaydi, lekin uni `manual_action_required` deb belgilaydi va avtomatik nashr qilmaydi (yoki stikersiz variantini nashr qiladi — Brand Settings'da tanlanadi).
4. Nashr limiti qattiq kodlanmaydi — har nashrdan oldin `/{ig-user-id}/content_publishing_limit` so'raladi.
5. `is_ai_generated` parametri (AI info label) qo'llab-quvvatlanadi — AI yaratgan media uchun default holatda yoqiladi (sozlanadigan).

## 5. AI agent arxitekturasi

### 5.1 Tamoyil
Orchestrator **LLM emas, deterministik state machine**. U har bir qadamni alohida `AgentTask` sifatida queue'ga qo'yadi; har bir mutaxassis agent = *(system prompt + Pydantic input + Pydantic output + ruxsatlar + budjet)*. Bu cheksiz loop'ni arxitektura darajasida yo'q qiladi.

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Researching: Daily prompt parse qilindi
    Researching --> Planning: Analyst + Research + Strategist
    Planning --> Generating: Content Planner
    Generating --> QualityChecking: Hook → Copy → Design/Reels/Stories
    QualityChecking --> Generating: QC rad etdi (max 2 marta)
    QualityChecking --> Scheduled: QC o'tdi + AUTO_PUBLISH
    QualityChecking --> Failed: QC limit tugadi
    Scheduled --> Publishing: scheduled_at <= now
    Publishing --> Published
    Publishing --> Scheduled: vaqtinchalik xato (backoff)
    Publishing --> Failed: retry limit
    Pending --> Cancelled
    Scheduled --> Cancelled
```

### 5.2 Agentlar xaritasi

| # | Agent | Kirish | Chiqish | Tashqi ruxsat |
|---|---|---|---|---|
| 1 | Main Orchestrator | DailyPlan | AgentTask grafi | DB yozish (task) |
| 2 | Marketing Strategist | profil, insights, brand | MarketingStrategy, pillars, segments | Claude |
| 3 | Research | mavzu, pillar | faktlar ro'yxati + manba holati | Claude (uydirma statistikaga taqiq) |
| 4 | Instagram Analyst | IG media + insights | top/zaif kontent tahlili | Meta read |
| 5 | Hook Specialist | mavzu, auditoriya, maqsad | 29 hook baholari, top-3, tanlov | Claude |
| 6 | Copywriter | hook, brief, brand voice | caption, CTA, hashtag | Claude |
| 7 | Content Planner | strategiya + daily prompt | ContentItem'lar + vaqtlar | Claude, DB |
| 8 | Graphic Designer | slaydlar matni | image prompt'lar → MediaAsset | Image adapter, S3 |
| 9 | Reels Script | hook, brief | sahnalar, VO, subtitr, cover matni | Claude |
| 10 | Video Production | script + media | render qilingan MP4 | Video adapter, FFmpeg, S3 |
| 11 | Stories Manager | kunlik reja | Story spec (+ stiker holati) | Claude |
| 12 | Publisher | ScheduledPost | PublishedPost | Meta publish (faqat shu agent) |
| 13 | Analytics | IG insights | hisobotlar | Meta read |
| 14 | Growth Manager | hisobotlar + HookUsage natijalari | strategiyaga tuzatishlar | Claude |
| 15 | Quality Control | ContentVariant + media | score, policy hukmi, xatolar | Claude + deterministik tekshiruvlar |
| 16 | Security Monitoring | audit/activity log | anomaliya ogohlantirishlari | faqat o'qish + Notification |

**Ruxsat qoidasi:** Instagram'ga yozish huquqi faqat `Publisher`da; u esa faqat `QC.passed = true` va `auto_publish_allowed = true` bo'lgan variantni oladi. AI natijasi hech qachon to'g'ridan-to'g'ri Meta'ga ketmaydi.

### 5.3 Budjet va loop himoyasi
- Har `AgentTask`: `max_attempts` (default 3), `token_budget` (agent bo'yicha), `timeout`.
- Har `DailyPlan`: umumiy USD budjet (`AI_DAILY_BUDGET_USD`). Oshsa — `Failed` + notification.
- QC → Generating qaytishi max 2 marta.
- Noto'g'ri JSON: Pydantic validatsiya xatosi Claude'ga qaytariladi, max 2 ta tuzatish urinishi.

## 6. Nashr (publish) oqimi va idempotentlik

```mermaid
sequenceDiagram
    participant B as scheduler (Beat tick, 30s)
    participant DB as PostgreSQL
    participant Q as Redis/Celery
    participant W as worker (Publisher)
    participant M as Meta API

    B->>DB: SELECT ... WHERE status='scheduled' AND scheduled_at<=now() FOR UPDATE SKIP LOCKED
    B->>DB: status='queued', locked_until=now()+10m
    B->>Q: publish_post(scheduled_post_id) [task_id = idempotency_key]
    W->>DB: Redis lock publish:{id} + status tekshirish
    W->>M: GET content_publishing_limit
    alt ig_container_id yo'q
        W->>M: POST /{ig-id}/media (image_url/video_url, media_type)
        W->>DB: ig_container_id saqlash
    end
    loop status_code != FINISHED (backoff)
        W->>M: GET /{container}?fields=status_code
    end
    W->>M: POST /{ig-id}/media_publish (creation_id)
    W->>DB: PublishedPost(ig_media_id) + status='published'
```

Ikki marta joylanishdan himoya qatlamlari:
1. `scheduled_posts.idempotency_key` UNIQUE (`sha256(content_item_id + variant_version + account)`).
2. Dispatcher `FOR UPDATE SKIP LOCKED` — bir nechta scheduler nusxasi bo'lsa ham bitta qatorni faqat bittasi oladi.
3. Celery `task_id = idempotency_key` + Redis `SET NX` lock.
4. Container ID DB'da saqlanadi — retry'da yangi container yaratilmaydi.
5. `media_publish` javobi noaniq bo'lsa (timeout), qayta urinishdan oldin akkauntning so'nggi media'lari tekshiriladi (container ID / vaqt bo'yicha moslash).
6. `scheduled_at` dan oldin hech qachon publish qilinmaydi (worker ham qayta tekshiradi).

## 7. Restart va nosozliklarga chidamlilik
- Holat faqat PostgreSQL'da; Redis yo'qolsa dispatcher `queued` + `locked_until < now()` qatorlarni qayta queue'ga qo'yadi.
- Celery: `acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, SIGTERM'da warm shutdown.
- Retry: exponential backoff + jitter; xato turiga qarab (`retryable` / `permanent` / `reauth_required`).
- Mahalliy filesystem faqat vaqtinchalik (`/tmp/render/<job>`), natija darhol S3'ga.

## 8. Xavfsizlik (qisqacha; to'liq — `07-security.md`)
Google OAuth (state+nonce+PKCE), faqat `GOOGLE_ADMIN_EMAIL` super admin, Redis'da server-side sessiya, CSRF double-submit token, MultiFernet shifrlash, log'larda secret maskalash, fayl yuklashda MIME/magic-bytes tekshiruvi, SSRF himoyasi (tashqi URL'larni faqat allowlist orqali yuklash), Meta webhook `X-Hub-Signature-256` tekshiruvi, rate limiting, append-only audit.
