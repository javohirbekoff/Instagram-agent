# Google akkauntni almashtirish

Saytga endi bitta emas, **bir nechta Google akkaunt** bilan Super Admin sifatida kirish mumkin.
Hamma admin akkauntlar bir xil ma'lumotni ko'radi: o'sha Instagram akkauntlar, postlar va kalitlar.
Yangi akkauntga o'tganda hech narsa yo'qolmaydi.

## Birinchi marta (bir martalik yangilash)

Yangi kodni ishga tushirishdan oldin bazani yangilang (cmd):

```
cd C:\Users\ISHONCH\OneDrive\Desktop\xasan-ai-social-manager\backend
.venv\Scripts\activate
alembic upgrade head
python run_local.py
```

`alembic upgrade head` bir nechta admin bo'lishiga ruxsat beradi (migratsiya `0003`).

## 1-yo'l: saytdan (eng oson)

1. Hozirgi admin akkaunt bilan saytga kiring.
2. **API kalitlar** sahifasini oching. Eng tepada **"Kirish"** bo'limi bor.
3. **"Qo'shimcha admin Google akkauntlari"** maydoniga yangi Gmail'ni yozing.
   Bir nechta bo'lsa vergul bilan: `birinchi@gmail.com, ikkinchi@gmail.com`.
4. **O'zgarishlarni saqlash** tugmasini bosing.
5. Yuqoridagi **"Akkauntni almashtirish"** tugmasini bosing. Google akkaunt tanlash oynasi chiqadi.
   Yangi akkauntni tanlang.

Eslatmalar:
- Serverdagi `GOOGLE_ADMIN_EMAIL` dagi akkaunt **har doim** kira oladi. Uni saytdan o'chirib bo'lmaydi.
- O'zingiz kirib turgan akkauntni ro'yxatdan o'chirib bo'lmaydi (aks holda saytga kira olmay qolasiz).
  Avval boshqa akkaunt bilan kiring, keyin eskisini o'chiring.
- Akkaunt ro'yxatdan o'chirilsa, uning ochiq sessiyasi darhol tugaydi va u boshqa kira olmaydi.

## 2-yo'l: `.env` faylidan

`backend\.env` faylida:

```
GOOGLE_ADMIN_EMAIL=eski@gmail.com,yangi@gmail.com
```

Faqat yangisini qoldirsangiz ham bo'ladi: `GOOGLE_ADMIN_EMAIL=yangi@gmail.com`.
Faylni saqlang va serverni qayta ishga tushiring (**Ctrl+C**, keyin `python run_local.py`).
Railway'da: **Variables** bo'limida `GOOGLE_ADMIN_EMAIL` ni o'zgartiring.

## Google "Access blocked" yoki "ruxsat yo'q" desa

Google Cloud'dagi OAuth ilovangiz **Testing** holatida bo'lsa, Google faqat ro'yxatdagi
test foydalanuvchilarini kiritadi. Yangi Gmail'ni qo'shing:

1. https://console.cloud.google.com → loyihangiz → **Google Auth Platform** (yoki **APIs & Services → OAuth consent screen**).
2. **Audience** → **Test users** → **Add users** → yangi Gmail → **Save**.

Saytning o'zi rad etsa, kirish sahifasida sababi yoziladi (masalan, "ruxsat berilmagan" —
demak akkaunt hali ro'yxatga qo'shilmagan).

## Agentning AI akkaunti (Claude Pro) alohida

Saytga kirish akkaunti va agent ishlatadigan Claude obunasi bir-biriga bog'liq emas.
Agentni boshqa Claude Pro akkauntga o'tkazish uchun cmd'da:

```
claude
/logout
/login
```

`/login` da **"Claude account with subscription"** ni tanlab, kerakli akkaunt bilan kiring.
Keyin saytdagi **"Claude Code ulanishini tekshirish"** tugmasi bilan tekshiring.
Serverda (Railway) ishlasa: yangi akkaunt bilan `claude setup-token` qilib,
tokenni **API kalitlar → Claude Code token** maydoniga qayta kiriting.
