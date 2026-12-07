# 04 — API specification (v1)

Umumiy:
- Base: `/api/v1`. Swagger: `/api/docs` (production'da faqat super admin sessiyasi bilan), OpenAPI: `/api/openapi.json`.
- Auth: server-side sessiya cookie `xsm_session` (HttpOnly, Secure, SameSite=Lax). O'zgartiruvchi so'rovlar (`POST/PUT/PATCH/DELETE`) `X-CSRF-Token` header talab qiladi (double-submit, `xsm_csrf` cookie).
- Rollar: `SA` = super_admin, `A` = admin, `E` = editor, `V` = viewer.
- Xato formati (barcha endpointlar):
  ```json
  {"error": {"code": "META_TOKEN_EXPIRED", "message": "…", "request_id": "…", "details": {}}}
  ```
- Status kodlari: 200/201/202 (async task boshlandi)/204, 400 validatsiya, 401 sessiya yo'q, 403 rol yetmaydi yoki CSRF, 404, 409 dublikat/holat ziddiyati, 413 fayl katta, 415 MIME noto'g'ri, 422 Pydantic, 429 rate limit, 502 tashqi API xatosi, 503 bog'liqlik ishlamayapti.
- Ro'yxatlar: `?limit=&cursor=` (cursor pagination), `?q=` qidiruv, maydon filtrlari.

| Prefiks | Method & path | Rol | Tavsif |
|---|---|---|---|
| **auth** | GET `/auth/google/login` | — | state+nonce+PKCE yaratadi, Google'ga 302 |
| | GET `/auth/google/callback` | — | code exchange, id_token tekshiruvi, sessiya |
| | GET `/auth/me` | V | joriy foydalanuvchi + CSRF token |
| | POST `/auth/logout` | V | sessiyani o'chiradi |
| **admin** | GET/POST `/admin/users`, PATCH/DELETE `/admin/users/{id}` | SA | taklif qilish, rol berish (super_admin berib bo'lmaydi) |
| | GET `/admin/sessions`, DELETE `/admin/sessions/{id}` | SA | faol sessiyalar |
| **instagram** | GET `/instagram/oauth/start?login=instagram\|facebook` | A | Meta OAuth URL |
| | GET `/instagram/oauth/callback` | — (state bilan) | token → shifrlab saqlash, long-lived token |
| | GET `/instagram/accounts`, GET `/instagram/accounts/{id}` | V | ulangan akkauntlar, token holati |
| | POST `/instagram/accounts/{id}/sync` | A | profil + media sinxronlash (202) |
| | DELETE `/instagram/accounts/{id}` | SA | uzish, tokenni o'chirish |
| | GET `/instagram/accounts/{id}/media` | V | IG'dagi media (API'dan) |
| | GET/POST `/instagram/media/{ig_media_id}/comments`, POST `/instagram/comments/{id}/reply`, POST `/instagram/comments/{id}/hide` | E | kommentlar |
| | POST `/instagram/webhooks` / GET (verify) | Meta imzosi | webhook |
| **agents** | GET `/agents`, GET/PATCH `/agents/{key}` | V / SA | prompt, budjet, yoqish/o'chirish |
| | GET `/agents/{key}/executions` | V | ijro loglari, token, narx |
| **tasks** | POST `/tasks/daily` `{prompt, account_id, date?}` | E | DailyPlan yaratadi, parse qiladi (202) |
| | GET `/tasks/daily`, GET `/tasks/daily/{id}` | V | status + AgentTask daraxti |
| | POST `/tasks/daily/{id}/cancel`, POST `/tasks/{task_id}/retry` | E | |
| **strategy** | GET `/strategy?account_id=`, POST `/strategy/generate` | V / A | haftalik/oylik strategiya |
| | PATCH `/strategy/{id}`, POST `/strategy/{id}/activate` | A | |
| | CRUD `/strategy/pillars`, `/strategy/segments` | A | |
| **content** | GET `/content`, GET `/content/{id}` | V | variantlar, hook, QC hisoboti |
| | POST `/content` (qo'lda brief), POST `/content/{id}/regenerate` | E | 202 |
| | PATCH `/content/{id}/variants/{v}`, POST `/content/{id}/select-variant` | E | |
| | POST `/content/{id}/quality-check` | E | 202 |
| **calendar** | GET `/calendar?from=&to=` | V | Asia/Tashkent bo'yicha |
| | PATCH `/calendar/{scheduled_post_id}` `{scheduled_at}` | E | |
| **publisher** | POST `/publisher/schedule` `{content_id, variant_id, scheduled_at}` | E | 409 agar allaqachon rejalashtirilgan |
| | POST `/publisher/{id}/cancel`, POST `/publisher/{id}/retry` | E | |
| | GET `/publisher/queue`, GET `/publisher/published` | V | |
| | GET `/publisher/limit?account_id=` | V | `content_publishing_limit` jonli |
| **analytics** | GET `/analytics/overview?account_id=&range=` | V | mavjud metrikalar + "unavailable" ro'yxati |
| | GET `/analytics/posts`, GET `/analytics/posts/{id}` | V | |
| | GET `/analytics/reports?period=daily\|weekly\|monthly` | V | |
| | POST `/analytics/collect` | A | 202 |
| **hooks** | GET `/hooks/types`, GET `/hooks/usage`, GET `/hooks/performance` | V | 29 hook + natijalar |
| | POST `/hooks/score` `{topic, audience, goal}` | E | 29 hook bahosi (sinov uchun) |
| **media** | POST `/media/uploads` → presigned PUT; POST `/media/uploads/{id}/complete` | E | hajm/MIME/magic-bytes tekshiruvi |
| | GET `/media`, GET/DELETE `/media/{id}` | V / E | |
| | POST `/media/{id}/process` `{ops:[trim,aspect,subtitles,…]}` | E | FFmpeg (202) |
| | POST `/media/generate/image`, `/media/generate/video` | E | provider ulanmagan bo'lsa 503 `PROVIDER_NOT_CONNECTED` |
| **competitors** | GET/POST `/competitors`, DELETE `/competitors/{id}` | V / A | |
| | POST `/competitors/{id}/refresh`, GET `/competitors/{id}/snapshots` | A / V | Facebook Login yo'q bo'lsa 409 `REQUIRES_FACEBOOK_LOGIN` |
| **settings** | GET/PATCH `/settings/brand`, `/settings/ai`, `/settings/automation` | V / A | AUTO_PUBLISH toggle → AuditEvent |
| | GET `/settings/integrations` | V | har integratsiya: connected / not_connected / error (kalitlarsiz) |
| **logs** | GET `/logs/activity`, GET `/logs/audit` (SA), GET `/logs/errors` | V | |
| | GET `/logs/costs?from=&to=` | A | provider/kun/plan bo'yicha |
| **notifications** | GET `/notifications`, POST `/notifications/{id}/read`, POST `/notifications/read-all` | V | |
| **health** | GET `/health` | — | liveness (DB'siz) |
| | GET `/ready` | — | DB + Redis + migratsiya versiyasi |
| | GET `/api/v1/health/system` | A | worker/scheduler heartbeat, queue uzunligi |

Rate limit (default): auth endpointlar 10/min/IP; yozish 60/min/user; AI generatsiya endpointlari 10/min/user.
