"""استخراج جلسة حساب نايا (SOCIAL_SESSION_STRING).

شغّله على جوالك (تطبيق Termux أو Pydroid 3) أو على كمبيوترك — مو على السيرفر:
    pip install pyrogrammod TgCrypto-pyrofork
    python make_social_session.py

- يطلب منك: API_ID و API_HASH (نفس اللي عندك)، ورقم جوال حساب نايا الجديد، وكود الدخول،
  وكلمة سر التحقق بخطوتين لو مفعّلة.
- يطبع لك الجلسة: انسخها وحطها في ملف .env على السيرفر بسطر:
    SOCIAL_SESSION_STRING=الجلسة_هنا
- ⚠️ لا ترسل الجلسة ولا كود الدخول لأي أحد ولا داخل تلجرام: اللي معه الجلسة يقدر يتحكم بالحساب.
- ⚠️ هذا لحساب نايا الجديد بس — لا تسجل فيه برقم حساب مساعد الموسيقى.
"""
import asyncio

from pyrogram import Client


async def main() -> None:
    api_id = int(input("API_ID: ").strip())
    api_hash = input("API_HASH: ").strip()
    async with Client("naya_session_maker", api_id=api_id, api_hash=api_hash, in_memory=True) as client:
        me = await client.get_me()
        session = await client.export_session_string()
    print("\n✅ تم تسجيل الدخول باسم:", me.first_name, f"(@{me.username})" if me.username else "")
    print("\nانسخ السطر التالي كامل وحطه في ملف .env:\n")
    print(f"SOCIAL_SESSION_STRING={session}\n")


if __name__ == "__main__":
    asyncio.run(main())
