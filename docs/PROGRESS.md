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

## 2026-12-09 — Dashboard qayta dizayn
- `backend/app/web/` (index.html, app.css, app.js) to'liq qayta yozildi: chap menyu, KPI kartalar, 14 kunlik post grafigi, xizmatlar holati, agent konsoli (topshiriq → qadamlar timeline → Instagram telefon ko'rinishi), akkaunt kartalari, kalitlar sahifasi, tungi rejim.
- Faqat haqiqiy ma'lumot: obunachilar/postlar Instagram API'dan, grafik bazadagi joylangan postlardan. Ma'lumot bo'lmasa "—" yoki bo'sh holat.
- Agent timeline soxta progress ko'rsatmaydi: AI javobi kelguncha bitta "ishlamoqda" qadami va real soniya hisoblagichi.
- `GET /instagram/posts?limit=` (1–200) qo'shildi; OAuth redirectlari `?view=` ga o'tkazildi; CSP Google Fonts uchun kengaytirildi.
- Tekshirildi: `node --check`, `py_compile`, Playwright skrinshotlari (test javoblari bilan, xatosiz). Foydalanuvchi brauzerida va pytest bilan hali tekshirilmagan.

## 2026-12-09 (2) — Dashboard dizayni qayta ishlandi
- Foydalanuvchi talabi: "AI yasagandek" emas, professional mahsulotdek ko'rinsin. Gradient logo, binafsha rang, yumaloq kartalar va pill'lar olib tashlandi.
- Yangi tizim: IBM Plex Sans/Mono, neytral kulrang fon, bitta ko'k aksent, 6px radius, 1px chiziqlar, zich jadvallar, holat nuqtalari, Y-o'qli grafik, ish jurnali (haqiqiy vaqt belgilari bilan), buyruq satri (Enter — ishga tushirish), sidebar tepasida ulangan Instagram akkaunt.
- Tekshirildi: `node --check`, Playwright skrinshotlari (light/dark, test javoblari bilan, JS xatosiz). Foydalanuvchi brauzerida hali ko'rilmagan.

## 2026-12-09 (3) — Rejalashtirish va token yangilash
- `POST /instagram/accounts/{id}/schedule` (rasm hoziroq R2'ga yuklanadi, vaqt Toshkent bo'yicha, 2 daqiqa – 90 kun), `GET /instagram/scheduled`, `POST /instagram/scheduled/{id}/cancel`.
- `app/services/scheduler.py`: API ichidagi fon tsikli (har 30 s). Redis lock bilan bitta lider, `FOR UPDATE SKIP LOCKED` bilan qatorlarni band qilish. Faqat odam rejalashtirgan postlar joylanadi.
- Qayta urinish: faqat Meta "retryable" xatolarida, 2^n daqiqa (max 60), ko'pi bilan 5 urinish. Avvalgi container `PUBLISHED` bo'lsa yoki jarayon 15 daqiqadan ko'p uzilib qolsa — `manual_action_required` (dublikat post chiqarmaslik uchun qayta joylanmaydi).
- Instagram Login tokenlari 7 kundan eski bo'lsa har 6 soatda `graph.instagram.com/refresh_access_token` orqali yangilanadi; yaroqsiz bo'lsa akkaunt `reauth_required`.
- Dashboard: Nashr panelida "Hozir / Rejalashtirish", Postlar sahifasida "Rejadagi postlar" (bekor qilish) va "Tarix".
- Testlar yozildi: `tests/integration/test_scheduler.py` (5 ta), `test_meta_graph.py` ga token yangilash testi. **Bu muhitda ishga tushirilmadi** (FastAPI/SQLAlchemy o'rnatilmagan) — foydalanuvchi kompyuterida `pytest` bilan tekshirish kerak. JS `node --check` va Playwright skrinshotlari bilan tekshirildi.
- Haqiqiy Meta bilan sinalmagan.

## 2026-12-09 (4) — Ichki rasm saqlash (R2 ixtiyoriy)
- Foydalanuvchi talabi: R2 o'rniga oddiyroq yo'l. `media_blobs` jadvali (migratsiya `0002`), `DbStorage`, ochiq `GET /media/{key}`. R2/S3 kalitlari kiritilsa — R2, bo'lmasa — ichki saqlash (`get_storage`).
- Ichki saqlash faqat ochiq https `APP_BASE_URL` da ishlaydi (Railway). Localhost'da aniq xato beradi: Instagram localhost'dan rasm ololmaydi.
- Testlar yozildi (`test_builtin_storage_serves_media_and_refuses_localhost`, `test_builtin_storage_needs_public_https`), jadvallar soni testi 30 ga yangilandi. Bu muhitda ishga tushirilmadi.

## 2026-12-09 (5) — Bosh sahifa boyitildi
- `GET /api/v1/activity` — agent faoliyati lentasi (`activity_logs` dan, haqiqiy yozuvlar). `/content/preview` endi `draft_generated` yozuvini qoldiradi.
- Boshqaruv: sozlash holati (Google / AI / Instagram / rasm saqlash, n/4), akkaunt banneri (Instagram API'dan obunachi va post soni), 4 ko'rsatkich (30 kunda joylangan, rejada, keyingi postgacha qolgan vaqt, xatolar), SVG grafik (14/30 kun, hover tooltip), "Navbatda" ro'yxati, jonli faoliyat lentasi (60 s da yangilanadi).
- Ctrl/Cmd+K buyruqlar paneli; Agent sahifasida tayyor shablonlar.
- Tekshirildi: `node --check`, `py_compile`, Playwright skrinshotlari (light/dark, palette, test javoblari bilan). Python testlari bu muhitda ishga tushirilmadi.

## 2026-12-09 (6) — Claude obunasi (Pro/Max) provayderi
- `app/integrations/llm/claude_code.py`: `claude -p --output-format json --max-turns 1 --tools "" --no-session-persistence --strict-mcp-config --system-prompt-file …`, prompt stdin orqali, bo'sh vaqtinchalik papkada, `ANTHROPIC_API_KEY` bola jarayondan olib tashlanadi (obuna o'rniga API'dan pul yechilmasligi uchun), `--bare` ishlatilmaydi (u obuna loginini o'qimaydi). `subprocess.run` + `asyncio.to_thread` (Windows SelectorEventLoop asyncio subprocess'ni qo'llamaydi).
- Sozlamalar: `CLAUDE_CODE_ENABLED` (off/on), `CLAUDE_CODE_PATH`, `CLAUDE_CODE_MODEL`, `CLAUDE_CODE_OAUTH_TOKEN` (shifrlangan, server uchun). `LLM_PROVIDER=auto` da yoqilgan bo'lsa birinchi tanlanadi.
- `POST /api/v1/settings/claude-code/check` — `claude auth status` (o'rnatilganmi, kirilganmi, obuna yoki API kaliti). Kalitlar sahifasida tugma.
- Dockerfile: `INSTALL_CLAUDE_CODE=1` build argumenti (Railway) — sinalmagan.
- Testlar: `tests/unit/test_claude_code.py` (soxta CLI bilan; bu muhitda async bo'lmaganlari va adhoc async tekshiruv o'tdi). Haqiqiy Claude Code bilan sinalmagan. Manba: support.claude.com/en/articles/15036540, code.claude.com/docs/en/cli-reference, /headless.

## 2026-12-10 — Istalgan Google akkaunt bilan kirish + ishonchlilik
- Bir nechta Super Admin: `GOOGLE_ADMIN_EMAIL` vergul bilan ro'yxat; saytda **API kalitlar → Kirish** (`google_admin_emails`) orqali qo'shimcha akkauntlar. Hammasi bitta umumiy workspace'ni ko'radi.
- Ro'yxatdan o'chirilgan admin: sessiyasi darhol tugaydi, kirish rad etiladi (`removed_from_admins`). O'z akkauntini o'chirib qo'yish taqiqlangan (lock-out himoyasi). Env'dagi admin har doim kira oladi.
- Migratsiya `0003`: `uq_users_single_super_admin` indeksi olib tashlandi (`alembic upgrade head` kerak).
- Kirish xatolari sababi bilan: `/?error=access_denied&reason=...&email=...`, sahifada tushunarli matn. "Akkauntni almashtirish" tugmasi (chiqish + Google akkaunt tanlash).
- Tuzatilgan xato: kalitlarni saqlashda rollback'dan keyin `actor.email` o'qilishi `MissingGreenlet` (500) berardi.
- Claude Code: `--tools=` (Windows `claude.cmd` bo'sh argumentni buzardi), alohida `CLAUDE_CODE_TIMEOUT_SECONDS` (300 s), timeout endi 3 marta qayta urinilmaydi.
- Testlar: 118 ta (haqiqiy PostgreSQL 16 bilan) — hammasi o'tdi. Yangi: `tests/integration/test_account_switch.py`, migratsiya 0003 testi, email ro'yxati va Claude timeout testlari.
- Yo'riqnoma: `docs/AKKAUNT-ALMASHTIRISH.md`.

## 2026-12-11 — Instagram token ulash tuzatildi
- "Cannot parse access token" asl xatoni yashirardi: facebook host bo'sh ro'yxat qaytarsa, instagram host sinab ko'rilib uning xatosi ko'rsatilardi.
- Endi: tokendagi bo'sh joy/yangi qatorlar olib tashlanadi; IG... tokenlar faqat graph.instagram.com, qolganlari avval graph.facebook.com.
- Facebook token yaroqli, lekin IG biriktirilmagan bo'lsa — aniq o'zbekcha ko'rsatma chiqadi.
- discover_accounts: me/assigned_instagram_accounts bo'sh bo'lsa, me/accounts → instagram_business_account (Page orqali bog'langan IG) ham tekshiriladi.
- Testlar: 124 passed.
