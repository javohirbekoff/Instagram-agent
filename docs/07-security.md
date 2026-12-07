# 07 — Security dizayni (OWASP asosida)

| Talab | Yechim |
|---|---|
| OAuth state validation | `state` (32 bayt random) + `nonce` + PKCE `code_verifier` Redis'da 10 daqiqa, bir martalik; callback'da tekshirib o'chiriladi |
| Redirect URI validation | Redirect URI faqat env'dan (`GOOGLE_REDIRECT_URI`, `META_REDIRECT_URI`), so'rovdan olinmaydi; login'dan keyingi `next` parametri faqat nisbiy ichki yo'l |
| Super admin | `email == GOOGLE_ADMIN_EMAIL` **va** `email_verified == true` **va** `hd`/issuer tekshiruvi. Boshqa hisoblar faqat taklif bilan; super_admin rolini API orqali berib bo'lmaydi |
| Sessiya | Redis'da server-side, cookie'da faqat tasodifiy ID; idle 30 daq / absolyut 12 soat (env); login'da sessiya ID yangilanadi (fixation himoyasi) |
| CSRF | Double-submit token + `SameSite=Lax` + `Origin` header tekshiruvi |
| XSS | React escaping, `dangerouslySetInnerHTML` ishlatilmaydi, qat'iy CSP header'lar (Next middleware) |
| SQL injection | Faqat SQLAlchemy parametrlangan so'rovlar; xom SQL taqiqlanadi (lint qoidasi) |
| CORS | Default yopiq; faqat `FRONTEND_ORIGIN` |
| Rate limiting | Redis sliding window (IP + user) |
| Shifrlash | `TOKEN_ENCRYPTION_KEYS` (vergul bilan ajratilgan Fernet kalitlari, birinchisi aktiv) → MultiFernet; rotatsiya buyrug'i |
| Secret'lar | Faqat env; `.env` gitignore'da; log filter `access_token`, `Authorization`, `api_key`, `client_secret`, `code` qiymatlarini maskalaydi |
| Fayl yuklash | Presigned PUT faqat ruxsat etilgan MIME uchun, max hajm; `complete` bosqichida magic-bytes (`python-magic`/ffprobe) bilan haqiqiy tur tekshiruvi; nomlar server tomonidan UUID |
| SSRF | Foydalanuvchi bergan URL'dan yuklab olish yo'q; provider natijalari faqat ularning rasmiy domenlaridan (allowlist), private IP'lar bloklanadi |
| Webhook | `X-Hub-Signature-256` HMAC (App Secret) — `hmac.compare_digest` |
| Audit | `audit_events` append-only (trigger) |
| Dependency | `pip-audit` va `npm audit` CI'da; Dependabot |
| API kalitlar frontendga | Hech qachon; `/settings/integrations` faqat holatni qaytaradi |
