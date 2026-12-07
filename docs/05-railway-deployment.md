# 05 — Railway deployment arxitekturasi

> **Yangilanish (2026-12-07):** Railway `railway.toml`/`railway.json` (Config as Code) ni eskirgan deb e'lon qildi — yangi servislar uni ishlata olmaydi. Shuning uchun `railway/*.toml` fayllari yaratilmaydi; sozlamalar Railway panelida kiritiladi (Root Directory, Start/Pre-deploy command, Healthcheck). Amaliy qo'llanma: [`DEPLOY-RAILWAY.md`](DEPLOY-RAILWAY.md).

## Servislar (bitta Railway project ichida)

| Railway servis | Source | Root Directory | Dockerfile | Start | Pre-deploy |
|---|---|---|---|---|---|
| `api` | GitHub repo | `/backend` | `backend/Dockerfile` | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips=*` | `alembic upgrade head` |
| `worker` | shu repo | `/backend` | `backend/Dockerfile` | `celery -A app.workers.celery_app worker -Q ai,media,publish,insights,default --concurrency=$WORKER_CONCURRENCY` | — |
| `scheduler` | shu repo | `/backend` | `backend/Dockerfile` | `celery -A app.workers.celery_app beat --loglevel=info` | — |
| `frontend` | shu repo | `/frontend` | `frontend/Dockerfile` | `node server.js` | — |
| `Postgres` | Railway plugin | — | — | — | — |
| `Redis` | Railway plugin | — | — | — | — |

- `scheduler` **faqat 1 replika**. Baribir dispatcher `FOR UPDATE SKIP LOCKED` + Redis lock bilan himoyalangan, shuning uchun deploy paytida ikki nusxa qisqa vaqt birga ishlasa ham dublikat bo'lmaydi.
- `api` — `healthcheckPath = /ready`; `worker`/`scheduler` — `restartPolicyType = ON_FAILURE`.
- Migratsiya faqat `api` pre-deploy'da ishlaydi (worker/scheduler bir xil image, lekin migratsiya qilmaydi).

## Tarmoq
- Ommaviy domen: faqat `frontend` (va Meta/Google callback'lari uchun `api` ga ham public domen kerak — callback URL'lar `https://<api-domain>/api/v1/...` yoki frontend proxy orqali `https://<frontend-domain>/api/v1/...`; tavsiya — **frontend proxy orqali**, shunda cookie bitta domenda qoladi).
- Ichki: `frontend` → `http://${{api.RAILWAY_PRIVATE_DOMAIN}}:${{api.PORT}}`.
- DB/Redis URL'lari Railway reference variable'lari: `DATABASE_URL=${{Postgres.DATABASE_URL}}`, `REDIS_URL=${{Redis.REDIS_URL}}`.

## Persistent ma'lumot
- PostgreSQL — barcha holat.
- S3-compatible bucket — barcha media (Railway konteyner filesystem'i vaqtinchalik).
- Redis — faqat vaqtinchalik (queue, lock, sessiya, rate limit). Redis yo'qolsa: sessiyalar tugaydi (qayta login), task'lar DB'dan tiklanadi.

## Connection pooling
- API: async engine `pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=1800`.
- Worker: sync engine `pool_size=WORKER_CONCURRENCY, max_overflow=2`.
- Railway Postgres default `max_connections` bilan sig'ishi uchun umumiy hisob README'da beriladi.

## Graceful shutdown
- Uvicorn SIGTERM → in-flight so'rovlarni tugatadi (`--timeout-graceful-shutdown 20`).
- Celery SIGTERM → warm shutdown; `acks_late` tufayli tugamagan task qayta queue'ga qaytadi; publish task'lari idempotent.

## Deploy ketma-ketligi (Phase 9 da batafsil qo'llanma)
1. Railway project → Postgres, Redis qo'shish.
2. GitHub repo'dan 4 servis yaratish, har biriga config file path ko'rsatish.
3. Env variable'lar (`.env.example` bo'yicha) — shared variables + servisga xoslari.
4. `api` deploy → migratsiya → `/ready` yashil.
5. `worker`, `scheduler`, `frontend` deploy.
6. Google Cloud Console va Meta App Dashboard'ga production redirect URI'larni qo'shish.
