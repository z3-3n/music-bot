"""مدفوعات مملكة زينا بنجوم تلجرام ⭐ (VIP) — جهة البوت.

• /vip بالخاص ← المزايا + زرين فاتورة (٣٠ يوم مرة وحدة، أو اشتراك شهري يتجدد) + زر اللعبة.
  ومن داخل اللعبة: «vip_invoice» يرجع رابط فاتورة ← Telegram.WebApp.openInvoice.
• pre_checkout_query ← نتأكد (KINGDOM.vip_check) ونرد خلال ثواني (تلجرام تلغي الدفع بعد ١٠ ثواني).
• successful_payment ← KINGDOM.vip_paid (رقم العملية فريد ← ما تنحسب مرتين) + تأكيد للاعب + تنبيه للمطور.
• refunded_payment ← KINGDOM.vip_refunded (تنشال نفس المدة).
• /paysupport (إلزامي بشروط تلجرام للمطورين) ← رسالة اللاعب توصل للمطور مع أرقام عملياته.
• /terms ← شروط الشراء.
• للمطور الأساسي بالخاص: /stars (ملخص الدخل ورصيد نجوم البوت) و /refund_star <رقم العملية> (استرجاع كامل).

الراوتر هذا ينضاف أول واحد بـ main.py ← رسائل الدفع ما يمسكها راوتر ثاني قبله.
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Message, PreCheckoutQuery)

from zina.kingdom import config as C
from zina.kingdom import vip as V

log = logging.getLogger("zina.kingdom.payments")
router = Router(name="kingdom_pay")
RUN: dict = {"bot": None}
CHECK_TIMEOUT = 7.0                  # (تلجرام تعطينا ١٠ ثواني للرد)
SUPPORT_GAP = 60.0                   # رسالة دعم وحدة كل دقيقة لكل لاعب
_support_at: dict[int, float] = {}

TERMS = (
    "📜 <b>شروط الشراء — مملكة زينا</b>\n"
    "• الدفع بنجوم تلجرام ⭐ عن طريق تلجرام نفسه — البوت ما يشوف أي بيانات دفع.\n"
    "• VIP ميزة رقمية داخل اللعبة بس: تتفعّل أول ما توصل الدفعة، ومدتها ٣٠ يوم (تنضاف فوق الباقي).\n"
    "• الاشتراك الشهري يتجدد تلقائياً وتقدر تلغيه بأي وقت من إعدادات تلجرام — يبقى شغال لين نهاية الشهر المدفوع.\n"
    "• ما فيه صناديق حظ ولا مراهنات — اللي تشتريه واضح ومحدد.\n"
    "• المشتريات بالنجوم مربوطة بحسابك وما تنتقل لغيرك.\n"
    "• لو صار خطأ بالتفعيل أو عندك مشكلة: /paysupport مع وصف المشكلة. الاسترجاع (لو انقبل) يرجع النجوم كاملة "
    "ويشيل نفس مدة VIP.\n"
    "• أي تلاعب أو استرجاع بعد الاستخدام بسوء نية ممكن يوقف حسابك باللعبة."
)


def _kingdom():
    from zina.kingdom.service import KINGDOM

    return KINGDOM


def _owners() -> set[int]:
    from zina.config import OWNER_IDS

    return set(OWNER_IDS)


async def invoice_link(plan: str, uid: int) -> str:
    """رابط فاتورة نجوم (XTR) — provider_token فاضي (شرط تلجرام للسلع الرقمية)."""
    bot = RUN.get("bot")
    if bot is None:
        raise RuntimeError("bot not ready")
    spec = C.VIP_PLANS[plan]
    return await bot.create_invoice_link(
        title=spec["title"], description=spec["desc"], payload=V.make_payload(plan, uid), currency="XTR",
        prices=[LabeledPrice(label="VIP", amount=spec["stars"])],
        subscription_period=C.SUBSCRIPTION_PERIOD if spec["sub"] else None)


def _vip_text() -> str:
    perks = "\n".join(f"{e} <b>{t}</b> — {d}" for e, t, d in C.VIP_PERKS)
    prices = "\n".join(f"• {p['title']}: <b>{p['stars']} ⭐</b>" for p in C.VIP_PLANS.values())
    return (f"👑 <b>VIP مملكة زينا</b>\n\n{perks}\n\n{prices}\n\n"
            "الدفع بنجوم تلجرام ⭐ — يتفعّل فوراً بعد الدفع. الشروط: /terms • مساعدة الدفع: /paysupport")


async def _vip_markup(uid: int) -> InlineKeyboardMarkup:
    rows = []
    for plan, spec in C.VIP_PLANS.items():
        link = await invoice_link(plan, uid)
        label = f"{'🔁 اشتراك شهري' if spec['sub'] else '👑 ٣٠ يوم'} — {spec['stars']} ⭐"
        rows.append([InlineKeyboardButton(text=label, url=link)])
    from zina.kingdom.router import kingdom_button

    button = kingdom_button()
    if button is not None:
        rows.append([button])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ─────────── /vip ───────────
@router.message(Command("vip"))
async def vip_command(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.reply("👑 اشتراك VIP مملكة زينا بالخاص بس — اكتب /vip بخاص البوت.")
        return
    kingdom = _kingdom()
    await kingdom.open()
    now = time.time()
    async with kingdom.lock:
        has = await kingdom._kingdom(message.from_user.id) is not None
        until, _sub = await kingdom._vip_row(message.from_user.id)
    if not has:
        await message.answer("🏰 سوّ مملكتك أول (اكتب «المملكة») وبعدها تقدر تشترك VIP.")
        return
    state = (f"\n\n✅ VIP شغال عندك — باقي {max(1, int((until - now) // 86400))} يوم." if until > now else "")
    try:
        markup = await _vip_markup(message.from_user.id)
    except (TelegramAPIError, RuntimeError):
        log.exception("vip invoice link")
        await message.answer("⚠️ ما قدرت أجهز فاتورة النجوم الحين — جرّب بعد شوي.")
        return
    await message.answer(_vip_text() + state, reply_markup=markup)


@router.message(Command("terms"))
async def terms_command(message: Message) -> None:
    await message.answer(TERMS)


@router.message(Command("paysupport"))
async def paysupport_command(message: Message, command: CommandObject) -> None:
    user = message.from_user
    if user is None:
        return
    text = (command.args or "").strip()
    if not text:
        await message.answer("🧾 <b>مساعدة الدفع</b>\nاكتب: <code>/paysupport</code> وبعدها وصف المشكلة بنفس الرسالة "
                             "(مثلاً: دفعت ونجومي انخصمت بس VIP ما تفعّل). رسالتك توصل لمطور البوت مباشرة.")
        return
    now = time.time()
    if now - _support_at.get(user.id, 0.0) < SUPPORT_GAP:
        await message.answer("⏳ وصلت رسالتك — انتظر دقيقة قبل ترسل ثانية.")
        return
    _support_at[user.id] = now
    if len(_support_at) > 2000:
        _support_at.clear()
    kingdom = _kingdom()
    await kingdom.open()
    async with kingdom.lock:
        rows = await kingdom.store.all("SELECT charge_id, stars, status FROM zk2_payments WHERE uid=? "
                                       "ORDER BY id DESC LIMIT 5", (user.id,))
    pays = "\n".join(f"• <code>{c}</code> — {s}⭐ ({st})" for c, s, st in rows) or "• ما فيه دفعات مسجلة"
    note = (f"🧾 <b>طلب مساعدة دفع</b> (مملكة زينا)\nالمستخدم: <code>{user.id}</code>\n"
            f"آخر دفعاته:\n{pays}\n\nالرسالة:\n{_esc(text[:1500])}\n\nللاسترجاع: <code>/refund_star رقم_العملية</code>")
    sent = False
    for owner in _owners():
        try:
            await message.bot.send_message(owner, note)
            sent = True
        except TelegramAPIError:
            pass
    await message.answer("✅ وصلت رسالتك للمطور — بيرد عليك بأقرب وقت." if sent
                         else "⚠️ ما قدرت أوصل رسالتك الحين — جرّب بعد شوي.")


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ─────────── الدفع ───────────
@router.pre_checkout_query(F.invoice_payload.func(V.is_ours))
async def pre_checkout(query: PreCheckoutQuery) -> None:
    kingdom = _kingdom()
    try:
        await kingdom.open()
        error = await asyncio.wait_for(
            kingdom.vip_check(query.from_user.id, query.invoice_payload, query.total_amount, query.currency),
            CHECK_TIMEOUT)
    except Exception:  # noqa: BLE001 — أي خطأ ← نرفض (ما ينخصم شي) بدل ما ننتظر لين تلغيه تلجرام
        log.exception("vip pre_checkout")
        error = "صار خطأ مؤقت — جرّب مرة ثانية بعد شوي."
    try:
        if error:
            await query.answer(ok=False, error_message=error[:200])
        else:
            await query.answer(ok=True)
    except TelegramAPIError:
        log.exception("answer pre_checkout")


def _ours_paid(payment) -> bool:
    return payment is not None and V.is_ours(payment.invoice_payload)


@router.message(F.successful_payment.func(_ours_paid))
async def successful_payment(message: Message) -> None:
    pay = message.successful_payment
    user = message.from_user
    kingdom = _kingdom()
    try:
        await kingdom.open()
        res = await kingdom.vip_paid(user.id, user.full_name, pay.telegram_payment_charge_id, pay.invoice_payload,
                                     pay.total_amount, pay.currency, bool(pay.is_recurring))
    except Exception:  # noqa: BLE001 — الدفعة وصلت بس ما انحفظت ← نبلغ المطور برقمها (يقدر يسترجعها)
        log.exception("vip successful_payment")
        await _notify_owners(message, f"⚠️ دفعة VIP وصلت وما قدرت أفعّلها!\nالمستخدم: <code>{user.id}</code>\n"
                                      f"العملية: <code>{pay.telegram_payment_charge_id}</code> — {pay.total_amount}⭐")
        await message.answer("⚠️ وصلت دفعتك بس صار خطأ بالتفعيل — المطور وصله تنبيه برقم العملية وبيحلها. "
                             "تقدر تكتب /paysupport بعد.")
        return
    if res.get("status") == "unmatched":
        await message.answer("⚠️ وصلت دفعتك بس الطلب ما يطابق حسابك — اكتب /paysupport وبنرجع لك نجومك.")
        await _notify_owners(message, f"⚠️ دفعة ما تطابق: <code>{pay.telegram_payment_charge_id}</code> من "
                                      f"<code>{user.id}</code> — {pay.total_amount}⭐")
        return
    if not res.get("new"):
        return                                                       # نفس الدفعة مرة ثانية ← سبق وأكدناها
    days = max(1, int((res["until"] - time.time()) // 86400))
    from zina.kingdom.router import kingdom_button

    button = kingdom_button()
    markup = InlineKeyboardMarkup(inline_keyboard=[[button]]) if button else None
    await message.answer(f"👑 <b>تفعّل VIP!</b> شكراً لدعمك ⭐\nباقي لك <b>{days}</b> يوم.\n"
                         "جيشك صار أقوى، وعندك آلة حصار زيادة، وعين الصقر ودرع الرمال بكل هجوم.",
                         reply_markup=markup)
    plan = C.VIP_PLANS.get(res.get("plan") or "", {})
    await _notify_owners(message, f"⭐ دفعة VIP جديدة: <b>{pay.total_amount}⭐</b> — "
                                  f"{plan.get('title', '')}{' (تجديد)' if pay.is_recurring else ''}")


@router.message(F.refunded_payment)
async def refunded_payment(message: Message) -> None:
    ref = message.refunded_payment
    if not V.is_ours(ref.invoice_payload):
        return
    kingdom = _kingdom()
    try:
        await kingdom.open()
        res = await kingdom.vip_refunded(message.from_user.id, ref.telegram_payment_charge_id)
    except Exception:  # noqa: BLE001
        log.exception("vip refunded_payment")
        return
    if res.get("new"):
        await message.answer(f"↩️ رجعت لك {ref.total_amount}⭐ — وانشالت مدة VIP حقت هذي الدفعة.")


async def _notify_owners(message: Message, text: str) -> None:
    for owner in _owners():
        try:
            await message.bot.send_message(owner, text)
        except TelegramAPIError:
            pass


# ─────────── للمطور ───────────
def _is_owner_private(message: Message) -> bool:
    return message.from_user is not None and message.from_user.id in _owners() and message.chat.type == "private"


@router.message(Command("stars"))
async def stars_command(message: Message) -> None:
    if not _is_owner_private(message):
        return
    kingdom = _kingdom()
    await kingdom.open()
    r = await kingdom.vip_revenue()
    balance = ""
    try:
        bal = await message.bot.get_my_star_balance()
        balance = f"\n💰 رصيد نجوم البوت الحين: <b>{bal.amount}⭐</b>"
    except (TelegramAPIError, AttributeError):
        pass
    await message.answer(
        "⭐ <b>دخل مملكة زينا (VIP)</b>\n"
        f"• الدفعات: <b>{r['paid']}</b> — <b>{r['stars']}⭐</b>\n"
        f"• آخر ٣٠ يوم: {r['month']} — {r['month_stars']}⭐\n"
        f"• المسترجع: {r['refunded']} — {r['refunded_stars']}⭐\n"
        f"• VIP شغالين الحين: <b>{r['active']}</b>"
        + (f"\n• دفعات تحتاج مراجعة: {r['other']}" if r["other"] else "") + balance +
        "\n\nسحب النجوم من إعدادات البوت بتلجرام (Fragment). الاسترجاع: <code>/refund_star رقم_العملية</code>")


@router.message(Command("refund_star"))
async def refund_command(message: Message, command: CommandObject) -> None:
    if not _is_owner_private(message):
        return
    charge = (command.args or "").strip()
    if not charge:
        await message.answer("اكتب: <code>/refund_star رقم_العملية</code> (تلقاه برسالة /paysupport).")
        return
    kingdom = _kingdom()
    await kingdom.open()
    info = await kingdom.vip_payment(charge)
    if info is None:
        await message.answer("ما لقيت دفعة بهالرقم.")
        return
    if info["status"] == "refunded":
        await message.answer("هذي الدفعة مسترجعة من قبل.")
        return
    try:
        await message.bot.refund_star_payment(info["uid"], charge)
    except TelegramAPIError as exc:
        await message.answer(f"❌ تلجرام رفضت الاسترجاع: {_esc(str(exc))[:300]}")
        return
    await kingdom.vip_refunded(info["uid"], charge)
    await message.answer(f"↩️ رجعت {info['stars']}⭐ للمستخدم <code>{info['uid']}</code> وانشالت مدة VIP حقتها.")


@router.startup()
async def _remember_bot(bot, **_kwargs) -> None:
    RUN["bot"] = bot
    _kingdom().invoice_link = invoice_link
