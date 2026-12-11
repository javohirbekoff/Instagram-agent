# Railway'ga deploy va ishga tushirish

Hammasi **bitta servis**da ishlaydi: API + web dashboard. Railway'ga faqat 8 ta boshlang'ich qiymat kiritiladi. AI, Meta va rasm saqlash kalitlarini keyin **saytning o'zida** (Kalitlar sahifasi) kiritasiz.

> Railway yangi servislar uchun `railway.toml` (Config as Code) ni qabul qilmaydi — sozlamalar panelda kiritiladi.

## 1. GitHub'ga yuklash (har o'zgarishdan keyin)
```cmd
cd /d "%USERPROFILE%\OneDrive\Desktop\xasan-ai-social-manager"
git add .
git commit -m "update"
git push
```
GitHub → **Actions** sahifasida `backend-tests` natijasi yashil ✅ bo'lishi kerak.

## 2. Shifrlash kaliti (bir marta)
Python 3.12 o'rnatilgan bo'lsin (`winget install -e --id Python.Python.3.12`), so'ng:
```cmd
py -3.12 -m pip install cryptography
py -3.12 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
```
Chiqqan qiymat → `TOKEN_ENCRYPTION_KEYS`. **Uni yo'qotmang va o'zgartirmang**: o'zgarsa, saytda saqlangan kalitlar va Instagram tokenlari o'qilmay qoladi (qayta kiritish kerak bo'ladi).

## 3. Google login kalitlari
README.md → "Google OAuth kalitlarini olish". Redirect URI: `https://<domeningiz>/api/v1/auth/google/callback`.

## 4. Railway
1. https://railway.com → **New Project → Deploy from GitHub repo** → `Instagram-agent`.
2. Servis → **Settings**:
   - **Root Directory:** `/backend`
   - **Pre-deploy Command:** `alembic upgrade head`
   - **Healthcheck Path:** `/ready`
   - **Networking → Generate Domain** → domenni nusxalang
3. Canvas → **+ Create → Database → PostgreSQL**, keyin **+ Create → Database → Redis**.
4. Servis → **Variables → Raw Editor**:
```
APP_ENV=production
APP_BASE_URL=https://<domeningiz>
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
TOKEN_ENCRYPTION_KEYS=<2-qadamdagi qiymat>
GOOGLE_CLIENT_ID=<...>
GOOGLE_CLIENT_SECRET=<...>
GOOGLE_ADMIN_EMAIL=<sizning gmail>   # bir nechta bo'lsa vergul bilan: a@gmail.com,b@gmail.com
```
5. Deploy tugagach `https://<domeningiz>/ready` → `"status": "ok"`.

## 5. Saytda sozlash
1. `https://<domeningiz>` → **Continue with Google**.
2. **Kalitlar** sahifasi:
   - **AI:** Claude, ChatGPT yoki Gemini'dan bittasining API key + model nomi.
   - **Meta:** App ID, App Secret, Graph API versiyasi (masalan `v26.0`), Unified Login **Login URL**. Sahifada ko'rsatilgan **Redirect URL** ni Meta konfiguratsiyasiga qo'shing.
   - **Rasm saqlash:** shart emas — bo'sh qolsa rasmlar serverning o'z bazasida saqlanadi va `APP_BASE_URL/media/...` orqali Instagram'ga beriladi. Ko'p rasm bo'lsa Cloudflare R2 (pastga qarang).
3. **Instagram akkauntlar** → **Instagram'ni ulash** (yoki token bilan).
4. **Post yaratish** → mavzu → **AI bilan yaratish** → tahrirlash → rasm → **Instagram'ga joylash**.

## Cloudflare R2 (ixtiyoriy, bepul tarif)
Instagram rasmni ommaviy HTTPS manzildan o'zi yuklab oladi, shuning uchun ommaviy bucket kerak.
1. https://dash.cloudflare.com → **R2 Object Storage** → **Create bucket** (masalan `xasan-media`).
2. Bucket → **Settings → Public access → R2.dev subdomain → Allow**. Chiqqan `https://pub-....r2.dev` → **Public URL**.
3. R2 → **Manage R2 API Tokens → Create API token** → *Object Read & Write*, faqat shu bucket. Chiqqan **Access Key ID**, **Secret Access Key** va **endpoint** (`https://<account_id>.r2.cloudflarestorage.com`) ni saytdagi Kalitlar sahifasiga kiriting.

## Muammo bo'lsa
- `/ready` → `migrations: pending` → Pre-deploy Command to'g'ri yozilganini tekshiring.
- Login'dan keyin `access_denied` → `GOOGLE_ADMIN_EMAIL` aynan siz kirgan Gmail'mi? Yangi akkauntni qo'shish: `docs/AKKAUNT-ALMASHTIRISH.md`.
- Railway → servis → **Deployments → View logs** dagi xatoni menga yuboring (kalitlarni yashirib).


## Avtomatik joylash (scheduler)
- Rejalashtiruvchi API jarayonining ichida ishlaydi — alohida worker servis kerak emas.
- Railway'da servis **doim yoniq** bo'lishi kerak: Settings → **Serverless (App Sleeping) o'chiq**. Servis uxlasa, rejadagi postlar o'z vaqtida chiqmaydi (uyg'ongach chiqadi).
- Bir nechta replika bo'lsa ham post ikki marta joylanmaydi (Redis lock + `FOR UPDATE SKIP LOCKED`).
- To'xtatish: `SCHEDULER_ENABLED=false`.


## Claude obunasi (Pro/Max) bilan ishlash — ixtiyoriy
Agent Claude API kaliti o'rniga obunangiz hisobidan ishlashi mumkin (`claude -p`, Anthropic yordam markazi, 2026-10-07 yangilanishi).
1. Kompyuteringizda terminalda: `claude setup-token` → chiqqan uzoq muddatli tokenni nusxalang (chatga yubormang).
2. Railway → servis → Variables: `INSTALL_CLAUDE_CODE=1` (build paytida Claude Code o'rnatiladi), `CLAUDE_CODE_ENABLED=on`.
3. Tokenni saytdagi **API kalitlar → Claude Code token** maydoniga kiriting (shifrlanadi) yoki Railway'da `CLAUDE_CODE_OAUTH_TOKEN` sifatida.
4. Saytda **"Claude Code ulanishini tekshirish"** tugmasini bosing.
Eslatma: obuna limiti claude.ai'dagi chatlaringiz bilan umumiy. Railway'da o'rnatish yo'li hali sinalmagan.
