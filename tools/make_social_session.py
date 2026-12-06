"""استخراج جلسة حساب نايا (SOCIAL_SESSION_STRING) — كل الأسئلة بالعربي.

شغّله على جوالك (تطبيق Pydroid 3 أو Termux) أو كمبيوترك — مو على السيرفر:
    pip install pyrogrammod
    python make_social_session.py

- يطلب: API_ID و API_HASH (نفس اللي في ملف .env)، ورقم حساب نايا الجديد، وكود الدخول،
  وكلمة سر التحقق بخطوتين.
- يطبع سطر جاهز تنسخه لملف .env:   SOCIAL_SESSION_STRING=...
- ⚠️ لا ترسل الجلسة ولا كود الدخول لأي أحد ولا داخل أي محادثة: اللي معه الجلسة يتحكم بالحساب.
- ⚠️ لحساب نايا الجديد بس — مو رقم مساعد الموسيقى.
"""
import asyncio
import getpass
import os

from pyrogram import Client, errors

# حساب مساعد الموسيقى — ممنوع نستخدمه لنايا
MUSIC_ASSISTANT_IDS = {6718096038}


def ask(prompt: str) -> str:
    while True:
        value = input(prompt).strip()
        if value:
            return value


def ask_secret(prompt: str) -> str:
    try:
        return getpass.getpass(prompt).strip()
    except Exception:  # بعض تطبيقات الجوال ما تدعم الإخفاء
        return input(prompt).strip()


async def main() -> None:
    print("🌸 استخراج جلسة حساب نايا\n")
    api_id_text = ask("1) اكتب API_ID (أرقام بس، نفس اللي في ملف .env): ")
    if not api_id_text.isdigit():
        print("❌ API_ID لازم يكون أرقام بس. شغّل السكربت مرة ثانية.")
        return
    api_hash = ask("2) اكتب API_HASH (نفس اللي في ملف .env): ")
    phone = ask("3) اكتب رقم حساب نايا الجديد مع رمز الدولة، مثل +967712345678 : ").replace(" ", "")

    client = Client("naya_session_maker", api_id=int(api_id_text), api_hash=api_hash, in_memory=True)
    await client.connect()
    try:
        try:
            sent = await client.send_code(phone)
        except errors.PhoneNumberInvalid:
            print("❌ الرقم غلط. تأكد إنه يبدأ بـ + ورمز الدولة.")
            return
        except (errors.PhoneNumberBanned,):
            print("❌ هذا الرقم محظور من تلجرام.")
            return
        except errors.FloodWait as exc:
            print(f"❌ تلجرام يقول انتظر {exc.value} ثانية وجرب بعدها.")
            return
        except errors.RPCError as exc:
            if "API_ID" in str(exc):
                print("❌ API_ID أو API_HASH غلط.")
            else:
                print(f"❌ خطأ من تلجرام: {exc}")
            return

        print("\n📩 وصلك كود الدخول داخل تطبيق تلجرام (حساب نايا) من حساب «Telegram» الرسمي.")
        print("   ⚠️ لا ترسله لأحد ولا تلصقه في أي محادثة — تلجرام يلغيه.")
        for _ in range(3):
            code = ask("4) اكتب الكود (أرقام بس): ").replace(" ", "").replace("-", "")
            try:
                await client.sign_in(phone, sent.phone_code_hash, code)
                break
            except errors.PhoneCodeInvalid:
                print("❌ الكود غلط، جرب مرة ثانية.")
            except errors.PhoneCodeExpired:
                print("❌ الكود انتهى. شغّل السكربت من جديد.")
                return
            except errors.SessionPasswordNeeded:
                for _ in range(3):
                    password = ask_secret("5) الحساب عليه تحقق بخطوتين — اكتب كلمة السر (ما تظهر وانت تكتب): ")
                    try:
                        await client.check_password(password)
                        break
                    except errors.PasswordHashInvalid:
                        print("❌ كلمة السر غلط.")
                else:
                    return
                break
        else:
            return

        me = await client.get_me()
        if me.id in MUSIC_ASSISTANT_IDS:
            print("\n⛔ هذا حساب مساعد الموسيقى! ممنوع نستخدمه لنايا. سجّل برقم حساب نايا الجديد.")
            return
        session = await client.export_session_string()
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

    print(f"\n✅ تم تسجيل الدخول باسم: {me.first_name}" + (f" (@{me.username})" if me.username else ""))
    saved = save_file(session)
    if saved:
        print("\n📁 الطريقة الأسهل (بدون نسخ): انحفظت الجلسة في الملف:")
        print(f"   {saved}")
        print("   ارفعه للسيرفر من Files ← Upload (جنب main.py) وسوّ Restart.")
        print("   وبعدها احذف الملف من جوالك.")
    print("\n✍️ أو انسخ السطر اللي تحت كامل وحطه في ملف .env (سطر واحد):\n")
    print(f"SOCIAL_SESSION_STRING={session}\n")
    print(f"للتأكد: طول الجلسة {len(session)} حرف، وتبدأ بـ «{session[:6]}» وتخلص بـ «{session[-6:]}».")


def save_file(session: str) -> str:
    """يحفظ الجلسة في naya_session.txt (مجلد التنزيلات لو موجود)."""
    for folder in ("/storage/emulated/0/Download", "/sdcard/Download", os.path.expanduser("~/Downloads"), "."):
        if not os.path.isdir(folder):
            continue
        path = os.path.abspath(os.path.join(folder, "naya_session.txt"))
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"SOCIAL_SESSION_STRING={session}\n")
            return path
        except OSError:
            continue
    return ""


if __name__ == "__main__":
    asyncio.run(main())
