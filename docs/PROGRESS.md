# PROGRESS — XASAN AI SOCIAL MANAGER

> Keyingi sessiyada: avval shu faylni va `docs/` ni o'qing, mavjud kodni tekshiring, keyin davom eting. Mavjud kodni tekshirmasdan qayta yozmang.

| Phase | Holat | Izoh |
|---|---|---|
| 1 — Architecture | ✅ Tugadi (2026-12-07) | `docs/01…07` |
| 2 — Backend core | 🟡 Kod yozildi, **qisman test qilindi** (2026-12-07) | pastga qarang |
| 3 — Frontend | ⬜ | |
| 4 — Claude AI / agentlar / hook | ⬜ | |
| 5 — Content Studio / media | ⬜ | image/video provider tanlanadi |
| 6 — Meta integratsiya | ⬜ | |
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

## Ma'lum texnik qarz
- `0001_initial_schema` hozircha `Base.metadata.create_all` orqali quriladi. Birinchi production deploydan oldin `alembic revision --autogenerate` bilan aniq (explicit) migratsiyaga almashtirish kerak.
- Dependency versiyalari diapazon bilan berilgan; birinchi o'rnatishda `pip freeze` asosida lock fayl yaratiladi.

## PHASE 3 uchun vazifalar
Next.js (App Router, TS, Tailwind, shadcn/ui), login sahifasi (Continue with Google), `/api/*` → backend proxy, sidebar + 19 sahifa skeleti (faqat real ma'lumot, bo'sh holatlar), theme toggle, `/auth/me` asosidagi himoya, CSRF header'li API client.

## Ochiq qarorlar (foydalanuvchidan kerak)
- Image va Video generation provider (Phase 5)
- Object storage: Cloudflare R2 / AWS S3 / Railway Bucket
- Raqobatchilar moduli uchun Facebook Page + Facebook Login
