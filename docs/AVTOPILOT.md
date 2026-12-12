# Avtopilot — agent o'zi ishlaydi

Avtopilot yoqilganda agent sizning tasdig'ingizsiz quyidagilarni bajaradi:

1. **Tahlil** — har soatda joylangan post, Reels va Story'larning haqiqiy Instagram statistikasini
   oladi (qamrov, like, izoh, saqlash, ulashish). Story statistikasi 24 soatda yo'qoladi,
   shuning uchun u tezroq o'qiladi. Hech qanday raqam o'ylab topilmaydi.
2. **Reja** — bugungi limit va joylash vaqti (masalan 09:00–21:00) ichida keyingi formatni
   tanlaydi: post → Reels → Story. Feed postlar orasida kamida 3 soat (sozlanadi) bo'ladi;
   sizning qo'lda qo'ygan postlaringiz ham hisobga olinadi.
3. **Mavzu** — AI'dan yangi mavzu so'raydi. Promptda so'nggi 40 ta mavzu (takrorlamaslik uchun)
   va eng yaxshi/eng yomon natija bergan postlar bor — agent nima ishlaganidan o'rganadi.
4. **Yozish** — 29 ta hook baholanadi, eng yaxshisi bilan caption, hashtag, CTA va 3–4 ta
   qisqa asosiy fikr yoziladi.
5. **Sifat nazorati** — avtomatik tekshiruvlar (2200 belgi, 30 hashtag, taqiqlangan mavzular,
   tasdiqlanmagan raqamlar) + ikkinchi AI "muharrir" bahosi. Umumiy baho chegaradan
   (standart 70/100) past bo'lsa yoki muharrir rad etsa — joylanmaydi, agent yangi mavzu bilan
   yana bir marta urinadi. O'xshash mavzular rad etiladi.
6. **Dizayn** — post uchun 1080×1350 rasm, Story uchun 1080×1920 rasm, Reels uchun
   1080×1920 MP4 video (4–7 sahna, ~15 soniya) serverning o'zida yaratiladi
   (Pillow + FFmpeg, pullik API kerak emas).
7. **Joylash** — kontent "Rejadagi postlar" navbatiga qo'yiladi va vaqti kelganda mavjud
   rejalashtiruvchi joylaydi (dublikat himoyasi, qayta urinish, Instagram kunlik limiti
   tekshiruvi bilan). Navbatdagi istalgan postni "Postlar" bo'limida bekor qilish mumkin.

## Xavfsizlik chegaralari

| Chegara | Standart | Eng ko'pi |
|---|---|---|
| Kuniga post | 1 | 3 |
| Kuniga Reels | 1 | 2 |
| Kuniga Story | 2 | 5 |
| Feed postlar orasidagi vaqt | 180 daq | — (kamida 60) |
| Joylash vaqti | 09:00–21:00 | — |

* Bir vaqtda akkauntga faqat bitta avtopilot kontenti navbatda turadi; u joylanish vaqtidan
  ko'pi bilan 3 soat oldin tayyorlanadi.
* AI xato bersa: 15 daqiqa → 1 soat → 4 soat → 24 soat kutib qayta uriniladi.
* 24 soatda 3 ta joylash xatosi bo'lsa avtopilot to'xtaydi va "Davom ettirish" tugmasini
  kutadi (akkaunt bloklanmasligi uchun).
* Xato kun limitini "qaytarmaydi": muvaffaqiyatsiz urinish ham bugungi limitga kiradi.

## Boshqarish

Saytdagi **Avtopilot** sahifasi:

* **Yoqish / O'chirish** — darhol kuchga kiradi.
* **Hozir yaratish** — keyingi kontentni darhol tayyorlaydi (kunlik limit baribir amal qiladi).
* **Sozlamalar** — mavzu (nisha), auditoriya, til, uslub, CTA, taqiqlangan mavzular,
  limitlar, joylash vaqti, sifat chegarasi.
* **Natijalar** — har bir postning qamrovi, like, saqlash va engagement rate (ER).

Statistikani o'qish uchun Instagram tokenida `instagram_manage_insights` ruxsati bo'lishi
kerak; bo'lmasa faoliyat lentasida ogohlantirish chiqadi va kontent baribir joylanaveradi.

## Agentga buyruq berish

Bosh sahifadagi **«Agentga buyruq bering»** oynasiga oddiy so'z bilan yozing. Misollar:

- «Bugun 12:00 da auditoriyamga mos Reels va Story joyla, keyin 7 kunlik statistikani ber»
- «Keyingi 30 kun uchun reja tuz: har kuni 1 post, kun ora Reels, har kuni 2 ta Story»
- «Oxirgi 30 kunlik statistikani tahlil qil, nima qilishim kerak?»
- «Avtopilotni o'chir» / «Mavzuni sport ovqatlanishiga o'zgartir»

Agent buyruqni tahlil qiladi va:

1. Har bir vazifani aniq sana, soat va formatga ajratadi (reja **Avtopilot → Buyruq bo'yicha reja** bo'limida ko'rinadi, istalganini bekor qilish mumkin).
2. Har bir vazifani vaqtidan taxminan 1 soat oldin tayyorlaydi (matn, rasm yoki video), sifatini tekshiradi va o'z vaqtida joylaydi. Avtopilot o'chiq bo'lsa ham buyruq bajariladi.
3. Statistika so'ralsa — Instagram'dan haqiqiy raqamlarni olib, tahlil va tavsiyalar yozadi. Raqamlar o'ylab topilmaydi.

Chegaralar: bir kunda ko'pi bilan 3 post, 2 Reels, 5 Story (Instagram spam deb hisoblamasligi uchun); 90 kundan uzoq reja qabul qilinmaydi; o'tib ketgan vaqt bugun bo'lsa — 15 daqiqadan keyinga ko'chiriladi. Reja bor kunlarda avtopilot o'zidan qo'shimcha kontent qo'shmaydi.

## Statistika paneli

Bosh sahifada: qamrov, ko'rishlar, profil tashriflari, faol auditoriya, reaksiyalar, obunachilar (7 yoki 30 kun), kunlik qamrov grafigi, formatlar bo'yicha o'rtacha natija, eng yaxshi joylash soatlari va eng yaxshi postlar. Akkaunt statistikasi uchun `instagram_manage_insights` ruxsati kerak; ruxsat bo'lmasa, panel buni ochiq yozadi.

## Izoh va Direct xabarlarga avtomatik javob («Javoblar» sahifasi)

Agent har 2 daqiqada oxirgi postlardagi yangi izohlarni va Direct yozishmalarni tekshiradi va javob yozadi:

- Javob odamning tilida (o'zbek, rus, ingliz), qisqa va samimiy bo'ladi. Izohga — 1–2 gap, Direct'ga — to'liqroq.
- Agent faqat **«Agent biladigan ma'lumotlar»** maydonidagi faktlarga tayanadi (narx, manzil, ish vaqti, telefon, ko'p beriladigan savollar). Bilmagan narsasini o'ylab topmaydi: bunday xabarga muloyim «tez orada javob beramiz» deb yozadi va u **«Sizni kutmoqda»** ro'yxatiga tushadi.
- Spam, reklama, haqorat va botlarga javob berilmaydi.
- Har bir izoh va xabarga faqat bir marta javob beriladi; siz o'zingiz javob bergan izoh va yozishmalarga agent aralashmaydi.
- Izohlar 72 soatgacha, Direct xabarlar Meta qoidasiga ko'ra 24 soat ichida javob oladi. Soatiga ko'pi bilan 30 ta javob (sozlanadi).

Kerakli Meta ruxsatlari: izohlar uchun `instagram_manage_comments` (yoki `instagram_business_manage_comments`), Direct uchun `instagram_manage_messages` (yoki `instagram_business_manage_messages`). Facebook orqali ulangan akkauntlarda Direct xabarlar Instagram'ga bog'langan Facebook sahifa orqali yuboriladi. Ruxsat yetishmasa, agent bu kanalni 6 soatga to'xtatadi va «Javoblar» sahifasida sababini yozadi.

## AI rasm va video

Agent post, Story va Reels uchun rasm va videoni AI bilan o'zi yaratadi:

- **API kalitsiz (Claude obunasi)**: hech qanday kalit kiritmasangiz ham, ulangan Claude (Pro/Max obuna) rasmni o'zi chizadi. Claude vektor illyustratsiya (SVG) chizadi, agent uni 1080 px rasmga aylantiradi. Reels uchun Claude 3 ta sahna chizadi, agent ularni harakatli (sekin yaqinlashish, o'tishlar) videoga yig'adi. Bu fotosurat emas, chiroyli zamonaviy illyustratsiya uslubi. Sozlamada «Rasm va video kim yaratadi» = `claude` qilib faqat shu yo'lni tanlash mumkin.
- **Rasm** (post va Story): OpenAI (`gpt-image-…`) yoki Gemini (Nano Banana, `gemini-…-image`). Kalitni **API kalitlar** sahifasida kiriting — qaysi kalit bo'lsa, o'shani ishlatadi.
- **Video** (Reels): Gemini (`gemini-omni-…` yoki `veo-…`), 9:16 vertikal klip. Agent videoni Instagram talabiga moslaydi (1080×1920, 30 fps) va boshida hook matnini chiroyli qilib qo'yadi.
- Rasm ichiga matnni AI yozmaydi (AI o'zbekcha matnda xato qiladi): agent rasmni AI'dan oladi, matnni o'zi aniq va chiroyli qilib ustiga qo'yadi.
- Xarajat nazorati: kuniga AI rasm (standart 6) va AI video (standart 1) chegarasi. Chegara tugasa yoki AI xizmati xato bersa, post yo'qolmaydi — chiroyli matnli dizayn bilan chiqadi va sababi Avtopilot sahifasida ko'rinadi.
- AI yaratgan media Instagram'ga «AI bilan yaratilgan» deb belgilab yuboriladi.

## Har bir post statistikasi

**Postlar**, **Avtopilot** va bosh sahifadagi «Eng yaxshi postlar» jadvalida **Statistika** tugmasi bor. U Instagram'dan yangi raqamlarni oladi (qamrov, ko'rishlar, like, izoh, saqlash, ulashish, Reels uchun o'rtacha tomosha vaqti), faollik foizini hisoblaydi, natijani shu formatdagi 30 kunlik o'rtachangiz bilan solishtiradi va o'rnini ko'rsatadi. **AI tahlil qilsin** tugmasi esa nima ishlagani, nima ishlamagani va keyingi safar nima qilish kerakligini oddiy tilda yozib beradi.

## Agent o'zi o'rganadi

- **Har bir post, Reels va Story avtomatik tahlil qilinadi**: post va Reels 24 soatdan keyin, Story esa 18 soatda (yo'qolib ketishidan oldin). Tahlil «Statistika» oynasida ko'rinadi.
- **Profil kuniga bir marta tahlil qilinadi**: nima ishlayapti, nimani o'zgartirish kerak, asosiy mavzular, yangi hooklar va keyingi g'oyalar. Bu Avtopilot sahifasidagi «Profil tahlili va strategiya» bo'limida, «Hozir tahlil qilish» tugmasi bilan darhol yangilanadi.
- Agent har bir yangi g'oyani yozishda shu strategiya va oxirgi tahlillardagi maslahatlardan foydalanadi.
- Standart reja: kuniga 1 post, 1 Reels, 1 Story; rasm va videoni Claude obunasi chizadi (API kalitsiz).

## Instagram orqali ulash (tokensiz)

1. developers.facebook.com/apps → ilovangiz → **Instagram → API setup with Instagram login**.
2. **Business login settings**: «OAuth redirect URIs» ga `https://<saytingiz>/api/v1/instagram/oauth/callback` ni qo'shing va saqlang. Shu yerda **Instagram app ID** va **Instagram app secret** ni nusxalang.
3. Saytda **API kalitlar → Meta** bo'limiga «Instagram App ID» va «Instagram App Secret» ni kiriting.
4. **Instagram akkauntlar → Instagram orqali ulash** → Instagram'ga kiring → **Ruxsat berish**. Tamom.

Agent so'raydigan ruxsatlar: profil, post/Reels/Story joylash, izohlar, Direct xabarlar va statistika. Token 60 kun amal qiladi va agent uni o'zi yangilab turadi.
