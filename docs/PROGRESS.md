# PROGRESS — XASAN AI SOCIAL MANAGER

> Keyingi sessiyada: avval shu faylni va `docs/` ni o'qing, mavjud kodni tekshiring, keyin davom eting. Mavjud kodni tekshirmasdan qayta yozmang.

| Phase | Holat | Izoh |
|---|---|---|
| 1 — Architecture | ✅ Tugadi (2026-12-07) | `docs/01…07` |
| 2 — Backend core | 🟡 Kod yozildi, **qisman test qilindi** (2026-12-07) | pastga qarang |
| 3 — Frontend | 🟡 MVP dashboard (2026-12-07) | Vanilla HTML/JS, API ichida (`/`), bitta Railway servis. Next.js keyinroq |
| 4 — AI / agentlar / hook | 🟡 Boshlandi (2026-12-07) | LLM qatlami (Claude/ChatGPT/Gemini), 29 hook, post generatsiya + QC, `/content/preview`, `/settings/integrations` |
| 5 — Content Studio / media | ⬜ | image/video provider tanlanadi |
| 6 — Meta integratsiya | 🟡 MVP (2026-12-07) | Unified Login OAuth + token bilan ulash, rasmli post nashri. Reels/Carousel/Stories/insights yo'q |
| 7 — Automation | ⬜ | |
| 8 — Security & testing | ⬜ | |
| 9 — Railway | ⬜ | |

## PHASE 2 — nima yozildi
- `backend/pyproject.toml` (Python 3.12, dependency diapazonlari)
- `app/core`: config (Railway `DATABASE_URL` normalizatsiyasi, production tekshiruvlari), JSON logging + secret masking, MultiFernet crypto, timeutil (Asia/Tashkent), oauth_utils (state/PKCE/safe redirect), errors, Redis sessions (ID hash bilan), distributed lock, rate limit
- `app/db`: Base + naming convention, async (API) va sync (worker) engine, pooling
- `app/models`: 29 model (28 talab + CompetitorSnapshot). Fayllar domen bo'yicha birlashtirilgan: `user, instagram, brand, agent, content, publishing, system`
- Alembic: `env.py`, `0001_initial_schema` (+ `audit_events` append-only trigger)
- Google OAuth: Authorization Code + PKCE + state (bir martalik, GETDEL) + nonce; faqat `GOOGLE_ADMIN_EMAIL` super admin; boshqalar faqat taklif bilan; google `sub` almashtirib bo'lmaydi
- API: `/api/v1/auth/{google/login, google/callback, me, logout}`, `/api/v1/admin/users` (CRUD, super admin'ni o'zgartirib bo'lmaydi), `/health`, `/ready`, `/api/v1/health`, `/api/v1/ready`, Swagger `/api/docs` (production'da faqat super admin)
- Xavfsizlik: CSRF (double-submit + Origin), HttpOnly/SameSite=Lax cookie, security headers, rate limit (auth 10/min/IP), audit events
- `docker-compose.dev.yml` (ixtiyoriy, lokal)
- `backend/Dockerfile` (Railway build qiladi), `.github/workflows/backend-tests.yml` (GitHub Actions: haqiqiy PostgreSQL bilan to'liq testlar), `docs/DEPLOY-RAILWAY.md`
- Qaror: foydalanuvchi lokal Docker ishlatmaydi → testlar GitHub Actions'da, deploy Railway'da. Railway Config as Code eskirgan → sozlamalar panelda.

## PHASE 2 — test holati (halol hisobot)
Ish muhitida tarmoq yopiq edi — FastAPI, SQLAlchemy, Alembic, psycopg, httpx, redis, google-auth, pydantic-settings, fakeredis o'rnatib bo'lmadi.

| Test fayli | Holat |
|---|---|
| `unit/test_crypto.py`, `unit/test_logging.py`, `unit/test_timeutil_oauth_utils.py` | ✅ **22 ta test o'tdi** (1 ta haqiqiy xato topildi va tuzatildi: OAuth `code` loglarda maskalanmayotgan edi) |
| `unit/test_config.py`, `unit/test_google_claims.py`, `unit/test_redis_helpers.py` | ⚠️ **Ishga tushmagan** (paketlar yo'q) |
| `integration/test_migrations_and_models.py`, `integration/test_auth_api.py` | ⚠️ **Ishga tushmagan** (paketlar + PostgreSQL kerak) |
| Barcha `.py` fayllar | ✅ Python 3.12 bilan sintaksis kompilyatsiyasi o'tdi |

**PHASE 3 dan oldin majburiy:** GitHub Actions `backend-tests` natijasini ko'rib, xatolarni tuzatish; Railway'da `/ready` = ok.

## PHASE 4 (boshlanishi) — nima yozildi
- Foydalanuvchi qarori: istalgan AI provider kaliti bilan ishlash (Claude, ChatGPT, Gemini). `LLM_PROVIDER=auto` → birinchi ulangan provider.
- `app/integrations/llm/`: `base.py`, `http_providers.py` (REST, SDK'siz), `registry.py` (kalit yo'q → 503 PROVIDER_NOT_CONNECTED), `structured.py` (JSON + Pydantic, max 2 repair, backoff retry)
- `app/hooks_library/`: 29 hook katalogi, 6 mezonli vaznli scoring (0–100), top-3
- `app/services/content_generation.py`: 29 hookni baholash → eng yaxshisi → caption/hashtag/CTA/alt_text/image_prompt → deterministik QC (to'qima raqamlar, taqiqlangan mavzular, 2200/30 limitlar)
- API: `POST /api/v1/content/preview` (nashr qilmaydi), `GET /api/v1/settings/integrations` (faqat holat, secret'siz)
- Testlar: `unit/test_content_generation.py` — fake LLM bilan 12 ta test ✅ o'tdi (jami 34 passed lokal). HTTP provider adapterlar haqiqiy API bilan **sinalmagan** (kalit va tarmoq yo'q).

## MVP (2026-12-07) — foydalanuvchi talabi: saytga kirib kalitlarni o'zi kiritadi
- Qaror: dashboard Next.js emas, API ichida statik HTML/JS (`app/web/`) — bitta Railway servis, build bosqichi yo'q (muhitda npm yo'q edi). Next.js PHASE 3 to'liq versiyasida.
- `services/runtime_settings.py`: AI/Meta/S3 kalitlari saytdan kiritiladi, `system_settings` da MultiFernet bilan shifrlanadi, env ustidan yoziladi; secretlar API'dan hech qachon qaytmaydi. `GET/PUT /api/v1/settings/keys` (super admin, CSRF, audit).
- `integrations/meta/graph.py`: Unified Login (graph.facebook.com, `/me/assigned_instagram_accounts`) va Instagram Login tokenlari (graph.instagram.com, `/me`); container → status → publish; content_publishing_limit; xato klassifikatsiyasi.
- `integrations/storage.py` (boto3, R2/S3), `services/media_validation.py` (Pillow: haqiqiy tur, JPEG, 4:5–1.91 crop, ≤1440px, EXIF tozalash).
- `services/instagram_service.py`: token bilan ulash, nashr (idempotency key, 409 dublikat, Redis lock, to'liq tarix: ContentItem/Variant/MediaAsset/ScheduledPost/PublishedPost/ActivityLog).
- API: `/api/v1/instagram/{accounts, accounts/token, accounts/{id}/info, accounts/{id}/publish, oauth/start, oauth/callback, posts}`.
- Config: `FRONTEND_ORIGIN`, `GOOGLE_REDIRECT_URI`, `META_REDIRECT_URI` APP_BASE_URL'dan avtomatik; `SESSION_SECRET` endi majburiy emas.
- Testlar: lokal 43 passed (media 9, content 12). CI'da qo'shimcha: `test_meta_graph.py` (MockTransport), `test_runtime_settings.py`, `integration/test_dashboard_flow.py` (kalitlar, 503, connect+publish+409) — **hali ishga tushmagan**, GitHub Actions natijasini kutadi.
- Haqiqiy Meta/AI/R2 bilan sinalmagan. Ayniqsa Unified Login code→token almashinuvi (`/oauth/access_token`) hujjat asosida taxmin qilingan — birinchi haqiqiy ulanishda tekshirish kerak; muqobil yo'l: token bilan ulash.
- Hali yo'q: rejalashtirish (scheduler/worker), Reels/Carousel/Stories, insights, agentlar orkestratsiyasi, raqobatchilar.

## Ma'lum texnik qarz
- `0001_initial_schema` hozircha `Base.metadata.create_all` orqali quriladi. Birinchi production deploydan oldin `alembic revision --autogenerate` bilan aniq (explicit) migratsiyaga almashtirish kerak.
- Dependency versiyalari diapazon bilan berilgan; birinchi o'rnatishda `pip freeze` asosida lock fayl yaratiladi.

## PHASE 3 uchun vazifalar
Next.js (App Router, TS, Tailwind, shadcn/ui), login sahifasi (Continue with Google), `/api/*` → backend proxy, sidebar + 19 sahifa skeleti (faqat real ma'lumot, bo'sh holatlar), theme toggle, `/auth/me` asosidagi himoya, CSRF header'li API client.

## Qaror (2026-12-07)
Yangi Meta ilovalar Instagram Login'ni sozlay olmaydi → Instagram ulanishi **Unified Login** orqali (docs/06 boshidagi izoh). PHASE 6 shunga ko'ra yoziladi. Foydalanuvchi Meta App + Unified Login konfiguratsiyasini sozlamoqda.

## Ochiq qarorlar (foydalanuvchidan kerak)
- Image va Video generation provider (Phase 5)
- Object storage: Cloudflare R2 / AWS S3 / Railway Bucket
- Raqobatchilar moduli uchun Facebook Page + Facebook Login
