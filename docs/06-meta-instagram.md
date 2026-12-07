# 06 — Meta / Instagram integratsiyasi (rasmiy hujjatlar bilan solishtirilgan)

> **MUHIM YANGILANISH (2026-12-07):** Meta migratsiya qo'llanmasiga ko'ra *yangi yaratilgan ilovalar "Instagram API with Instagram Login" ni sozlay olmaydi*; yangi imkoniyatlar faqat **Unified Login** da chiqadi. Shuning uchun loyiha uchun asosiy ulanish **Instagram API with Unified Login** bo'ladi:
> - App business portfolio'ga ulangan bo'lishi kerak; Dashboard: Use cases → Manage messaging & content on Instagram → Customize → **API setup with Unified login** → configuration → Redirect URL → **Login URL**.
> - Token: Business Integration System User Access Token (code → Meta App ID/Secret bilan almashtiriladi); muddati konfiguratsiyaga bog'liq.
> - Host: `graph.facebook.com`; Facebook Page talab qilinmaydi.
> - Permissionlar `instagram_*` oilasi: `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_insights` (+ default konfiguratsiyadagi `instagram_manage_messages`, `ads_*`).
> - O'z akkauntini sinash: App roles → Instagram Tester, Development mode, Standard Access (App Review shart emas).
> - Env: `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI`, `META_LOGIN_CONFIG_ID` (PHASE 6 da `.env.example` yangilanadi).
> Quyidagi 1-bo'limdagi jadval tarixiy ma'lumot sifatida qoldirildi.

Tekshirilgan sana: 2026-12-07. Manba: https://developers.facebook.com/docs/instagram-platform/
Meta API versiyasi `META_GRAPH_API_VERSION` env orqali boshqariladi; kodda qattiq yozilmaydi.

## 1. Ulanish turlari

| | Business Login for Instagram (**asosiy**) | Facebook Login for Business (**ixtiyoriy**) |
|---|---|---|
| Host | `graph.instagram.com` | `graph.facebook.com` |
| Facebook Page | kerak emas | kerak |
| Token | Instagram user token, long-lived (60 kun), refresh | User/System user token |
| Publish (post, carousel, reels, stories) | ✅ | ✅ |
| Insights, kommentlar | ✅ | ✅ |
| Business Discovery (raqobatchilar) | ❌ | ✅ |
| Hashtag search | ❌ | ✅ |

Meta endi "Unified Login" ni ham taklif qiladi; dastur `login_type` maydoni orqali ikkala yo'lni qo'llab-quvvatlaydigan qilib loyihalandi.

## 2. Scope'lar (Business Login for Instagram)
- `instagram_business_basic`
- `instagram_business_content_publish`
- `instagram_business_manage_comments`
- `instagram_business_manage_insights`

Facebook Login (faqat raqobatchilar uchun): `instagram_basic`, `pages_show_list`, `pages_read_engagement`, `business_management` (kerakli minimal to'plam Phase 6 da App Review talablariga qarab yakunlanadi).

> Muhim: o'zingizning akkauntingiz app'da rol (Admin/Developer/Tester) ga ega bo'lsa, App Review'siz ishlaydi. Boshqa foydalanuvchilar uchun App Review va Advanced Access kerak.

## 3. Publish oqimi
1. Media → S3 → public HTTPS URL.
2. `POST /{ig-user-id}/media` — `image_url` yoki `video_url`, `media_type` (`REELS`, `STORIES`, `VIDEO` carousel elementi uchun, `CAROUSEL`), `is_carousel_item=true` carousel bolalari uchun, `caption`, ixtiyoriy `is_ai_generated=true`, rasmlar uchun `alt_text`.
3. Video uchun `GET /{container-id}?fields=status_code` — `FINISHED` bo'lguncha (backoff bilan).
4. `POST /{ig-user-id}/media_publish` `creation_id=<container-id>`.
5. Javobdagi media ID → `PublishedPost.ig_media_id`.
6. Har nashrdan oldin `GET /{ig-user-id}/content_publishing_limit`.

Carousel: avval har bir element uchun container (rasm/video, reels emas), keyin `media_type=CAROUSEL` + `children=[...]` container, so'ng publish.

## 4. Cheklovlar va ularning dasturdagi aksi
| Cheklov | Dastur qanday ishlaydi |
|---|---|
| Interaktiv story stikerlari (poll/quiz/question) API'da yo'q | Story `manual_action_required` yoki stikersiz variant (BrandProfile.story_sticker_policy) |
| `alt_text` reels/stories uchun yo'q | Faqat rasm post'larga yuboriladi |
| Raqobatchi ma'lumoti faqat Business Discovery orqali, faqat Business/Creator akkauntlar | Shaxsiy akkaunt → `not_business` holati; scraping yo'q |
| Media URL ommaviy bo'lishi shart | S3 public bucket yoki uzoq muddatli presigned URL |
| Insights metrikalari vaqt o'tishi bilan o'zgaradi (masalan `impressions` o'rniga `views`) | Metrikalar ro'yxati konfiguratsiyada; API xatosi bo'lgan metrika "unavailable" deb belgilanadi |

## 5. Media format tekshiruvi
Publish'dan oldin `services/media_validation.py` aspect ratio, o'lcham, davomiylik, codec, fayl hajmini tekshiradi. Aniq raqamlar (masalan Reels davomiyligi, rasm aspect oralig'i) Phase 6 boshida joriy rasmiy `IG User Media` reference sahifasidan olinib, bitta konfiguratsiya faylida saqlanadi va test bilan qoplanadi.
