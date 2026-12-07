# Railway'ga deploy (Dockersiz, Windows cmd)

> Railway endi yangi servislar uchun `railway.toml` (Config as Code) ni qabul qilmaydi — sozlamalar panelda kiritiladi.
> Hozircha faqat **api** servisi deploy qilinadi (PHASE 2). worker / scheduler / frontend keyingi bosqichlarda qo'shiladi.

## 1. Git o'rnatish (bir marta)
```cmd
winget install -e --id Git.Git
```
cmd'ni yopib qayta oching, so'ng:
```cmd
git config --global user.name "Ismingiz"
git config --global user.email "email@example.com"
```

## 2. GitHub repo
1. https://github.com/new → nom: `xasan-ai-social-manager` → **Private** → *Create repository* (README qo'shmang).
2. cmd:
```cmd
cd /d "%USERPROFILE%\OneDrive\Desktop\xasan-ai-social-manager"
git init -b main
git add .
git status
```
`git status` ro'yxatida `.env` **yo'qligini** tekshiring. Keyin (`<USERNAME>` ni o'zingiznikiga almashtiring):
```cmd
git commit -m "Phase 1-2: architecture and backend core"
git remote add origin https://github.com/<USERNAME>/xasan-ai-social-manager.git
git push -u origin main
```
Brauzerda GitHub login oynasi ochiladi — tasdiqlang.

3. GitHub → repo → **Actions** bo'limi: `backend-tests` avtomatik ishga tushadi. Natija (yashil ✅ yoki qizil ❌) — barcha testlarning haqiqiy natijasi.

## 3. Google OAuth kalitlari
README.md dagi "Google OAuth kalitlarini olish" bo'limi. Redirect URI keyinroq (4.5-qadamdan keyin) qo'shiladi.

## 4. Railway
1. https://railway.com → **New Project → Deploy from GitHub repo** → `xasan-ai-social-manager`.
2. Yaratilgan servis → **Settings**:
   - Service name: `api`
   - **Root Directory:** `/backend` (Dockerfile avtomatik topiladi)
   - **Pre-deploy Command:** `alembic upgrade head`
   - **Healthcheck Path:** `/ready`
   - **Restart Policy:** On Failure
3. Project canvas → **+ Create → Database → PostgreSQL**, keyin yana **+ Create → Database → Redis**.
4. `api` → **Variables → Raw Editor** ga joylang (qiymatlarni to'ldiring):
```
APP_ENV=production
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
SESSION_SECRET=<python bilan generatsiya qilingan>
TOKEN_ENCRYPTION_KEYS=<Fernet kalit>
GOOGLE_CLIENT_ID=<...>
GOOGLE_CLIENT_SECRET=<...>
GOOGLE_ADMIN_EMAIL=<sizning gmail>
APP_BASE_URL=https://<api-domen>
FRONTEND_ORIGIN=https://<api-domen>
GOOGLE_REDIRECT_URI=https://<api-domen>/api/v1/auth/google/callback
TIMEZONE=Asia/Tashkent
```
5. `api` → **Settings → Networking → Generate Domain** → domenni nusxalang va 4-qadamdagi `<api-domen>` o'rniga qo'ying.
6. Google Cloud Console → OAuth client → **Authorized redirect URIs** ga `https://<api-domen>/api/v1/auth/google/callback` qo'shing.
7. **Deploy** (yoki avtomatik qayta deploy).

Kalitlarni faqat o'z kompyuteringizda generatsiya qiling (Python yengil, ~30 MB: `winget install -e --id Python.Python.3.12`):
```cmd
py -3.12 -m pip install cryptography
py -3.12 -c "import secrets;print(secrets.token_urlsafe(64))"
py -3.12 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
```
Birinchisi → `SESSION_SECRET`, ikkinchisi → `TOKEN_ENCRYPTION_KEYS`. Begona saytlarda generatsiya qilmang.

## 5. Tekshirish
- `https://<api-domen>/ready` → `{"status":"ok", ...}` (database, redis, migrations: ok)
- `https://<api-domen>/api/v1/auth/google/login` → Google login → muvaffaqiyatli bo'lsa `/` ga qaytadi (frontend hali yo'q, shuning uchun `NOT_FOUND` JSON ko'rinishi normal)
- Keyin `https://<api-domen>/api/v1/auth/me` → sizning ma'lumotlaringiz va `"role": "super_admin"`
- `https://<api-domen>/api/docs` → Swagger (production'da faqat super admin sessiyasi bilan)

Frontend (PHASE 3) qo'shilganda `APP_BASE_URL`, `FRONTEND_ORIGIN`, `GOOGLE_REDIRECT_URI` frontend domeniga o'zgartiriladi.

## Ixtiyoriy
`api` → Settings → **Wait for CI** yoqilsa, Railway faqat GitHub testlari o'tgandan keyin deploy qiladi.
