# XASAN AI SOCIAL MANAGER

Instagram Business akkauntini rasmiy Meta API orqali boshqaradigan, Claude asosidagi AI marketing platformasi.

**Joriy holat:** MVP — Google login, saytdan kalit kiritish, AI bilan post yaratish (Claude/ChatGPT/Gemini), Instagram ulash va rasmli post joylash. Ishga tushirish: [`docs/DEPLOY-RAILWAY.md`](docs/DEPLOY-RAILWAY.md). Holat: [`docs/PROGRESS.md`](docs/PROGRESS.md).

## Hujjatlar
1. [Arxitektura](docs/01-architecture.md)
2. [Folder structure](docs/02-folder-structure.md)
3. [Database schema](docs/03-database-schema.md)
4. [API specification](docs/04-api-specification.md)
5. [Railway deployment](docs/05-railway-deployment.md)
6. [Meta / Instagram integratsiyasi](docs/06-meta-instagram.md)
7. [Security](docs/07-security.md)

## Backend'ni mahalliy ishga tushirish

Kerak: Python 3.12, Docker Desktop.

```bash
# 1) Postgres + Redis
docker compose -f docker-compose.dev.yml up -d

# 2) Python muhiti
cd backend
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -e ".[dev]"

# 3) Sozlamalar
copy ..\.env.example .env      # macOS/Linux: cp ../.env.example .env
# .env ichida: SESSION_SECRET, TOKEN_ENCRYPTION_KEYS, GOOGLE_* ni to'ldiring

# 4) Migratsiya va server
alembic upgrade head
uvicorn app.main:app --reload --port 8000
# http://localhost:8000/api/docs   http://localhost:8000/ready
```

## Testlar

```bash
cd backend
# Windows PowerShell:  $env:TEST_DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5433/xasan_test"
export TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5433/xasan_test
pytest -q
```
Integration testlar faqat nomida `test` bo'lgan bazada ishlaydi (sxemani o'chiradi). Haqiqiy Google/Meta'ga so'rov yuborilmaydi.

## Google OAuth kalitlarini olish
1. https://console.cloud.google.com → yangi project.
2. **APIs & Services → OAuth consent screen**: External, app nomi, o'z email'ingiz; Test users ga o'z Gmail'ingizni qo'shing.
3. **Credentials → Create credentials → OAuth client ID → Web application**.
4. **Authorized redirect URIs**: `http://localhost:3000/api/v1/auth/google/callback` (lokal) va keyin `https://<frontend-domeni>/api/v1/auth/google/callback` (Railway).
5. Client ID / Secret → `.env` dagi `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`. `GOOGLE_ADMIN_EMAIL` = o'z Gmail'ingiz.

Kalitlarni generatsiya qilish:
```bash
python -c "import secrets;print(secrets.token_urlsafe(64))"                               # SESSION_SECRET
python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"  # TOKEN_ENCRYPTION_KEYS
```

> Phase 3 (frontend) tayyor bo'lgunga qadar `localhost:3000` da Next.js yo'q; login'ni sinash uchun vaqtincha `APP_BASE_URL`/`GOOGLE_REDIRECT_URI` ni `http://localhost:8000` ga qo'yishingiz mumkin.
