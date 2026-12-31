"""VIP مملكة زينا — يندفع بنجوم تلجرام ⭐ الحقيقية (فاتورة XTR من البوت) — مو بعملة اللعبة.

التدفق (شروط تلجرام):
1) الفاتورة: «vip_invoice» من اللعبة (رابط فاتورة ← Telegram.WebApp.openInvoice) أو /vip بخاص البوت.
   payload = "zk1:<الخطة>:<uid>" (أقل من ١٢٨ بايت).
2) pre_checkout_query: vip_check يتأكد (الخطة موجودة، المبلغ والعملة صح، الدافع نفسه صاحب الطلب وعنده مملكة)
   — لازم الرد خلال ١٠ ثواني (قراءة وحدة من القاعدة).
3) التفعيل بس بعد successful_payment: vip_paid يحفظ telegram_payment_charge_id بـ zk2_payments (فريد) ←
   نفس الدفعة لو وصلت مرتين ما تنحسب مرتين. المدة تنضاف فوق الباقي (أو لين نهاية الاشتراك لو تلجرام عطتها).
4) refunded_payment / أمر الاسترجاع للمطور: vip_refunded يشيل نفس المدة اللي عطتها الدفعة بالضبط (مرة وحدة).

المزايا (كلها بالسيرفر): قوة +VIP_POWER بالهجوم، تدريب/صنع أسرع، آلة حصار زيادة، عين الصقر (الفخاخ تبان
بالاستكشاف)، درع الرمال (الفخ ما يضر)، وشارة 👑.
"""
from __future__ import annotations

import logging
import re

from zina.kingdom import config as C
from zina.kingdom.errors import KingdomError

log = logging.getLogger("zina.kingdom.vip")

PAYLOAD_RE = re.compile(r"^zk1:([a-z0-9]{1,16}):(\d{1,20})$")
INVOICE_TTL = 600                    # رابط الفاتورة يتخزن ١٠ دقايق لكل (خطة، لاعب) — ما نطلب تلجرام كل ضغطة


def make_payload(plan: str, uid: int) -> str:
    return f"zk1:{plan}:{int(uid)}"


def parse_payload(payload) -> tuple[str, int] | None:
    match = PAYLOAD_RE.fullmatch(payload or "") if isinstance(payload, str) else None
    if not match or match.group(1) not in C.VIP_PLANS:
        return None
    return match.group(1), int(match.group(2))


def is_ours(payload) -> bool:
    return isinstance(payload, str) and payload.startswith("zk1:")


class VipMixin:
    """يفترض من Service: store, lock, tx, clock, _kingdom, _event. invoice_link يحطه الراوتر وقت التشغيل."""

    invoice_link = None                # async (plan, uid) -> str  (البوت يسوي رابط فاتورة نجوم)
    _invoices: dict

    async def _vip_row(self, uid: int) -> tuple[float, str]:
        row = await self.store.one("SELECT vip_until, vip_sub FROM zk2_players WHERE uid=?", (int(uid),))
        return (float(row[0]), row[1]) if row else (0.0, "")

    async def _vip_active(self, uid: int, now: float) -> bool:
        until, _sub = await self._vip_row(uid)
        return until > now

    async def _vip_view(self, uid: int, now: float) -> dict:
        until, sub = await self._vip_row(uid)
        active = until > now
        return {"active": active, "until": until if active else 0, "sub": bool(sub) and active}

    # ─────────── الفاتورة (من اللعبة) ───────────
    async def vip_invoice(self, user: dict, body: dict) -> dict:
        plan = body.get("plan")
        if not isinstance(plan, str) or plan not in C.VIP_PLANS:
            raise KingdomError("bad_request")
        uid = int(user["id"])
        async with self.lock:
            if await self._kingdom(uid) is None:
                raise KingdomError("no_kingdom")
        if self.invoice_link is None:
            raise KingdomError("pay_down")
        now = self.clock()
        key = (plan, uid)
        hit = self._invoices.get(key)
        if hit and now - hit[1] < INVOICE_TTL:
            return {"link": hit[0], "plan": plan}
        try:
            link = await self.invoice_link(plan, uid)
        except Exception:  # noqa: BLE001 — خطأ تلجرام ما يطيّح اللعبة
            log.exception("vip invoice link")
            raise KingdomError("pay_down") from None
        if len(self._invoices) > 500:
            self._invoices.clear()
        self._invoices[key] = (link, now)
        return {"link": link, "plan": plan}

    # ─────────── pre_checkout (لازم سريع) ───────────
    async def vip_check(self, uid: int, payload: str, amount: int, currency: str) -> str:
        """"" = تمام، وإلا سبب الرفض (يطلع للدافع بتلجرام)."""
        parsed = parse_payload(payload)
        if parsed is None:
            return "الطلب غير معروف — افتح VIP من جديد من اللعبة."
        plan, owner = parsed
        spec = C.VIP_PLANS[plan]
        if currency != "XTR" or int(amount) != spec["stars"]:
            return "السعر تغيّر — افتح VIP من جديد من اللعبة."
        if int(uid) != owner:
            return "هذي الفاتورة لحساب ثاني — كل لاعب يشتري من حسابه."
        async with self.lock:
            k = await self._kingdom(int(uid))
            row = await self.store.one("SELECT banned FROM zk2_players WHERE uid=?", (int(uid),))
        if k is None:
            return "سوّ مملكتك أول من اللعبة وبعدين اشترك."
        if row and row[0]:
            return "حسابك موقوف باللعبة."
        return ""

    # ─────────── بعد الدفع ───────────
    async def vip_paid(self, uid: int, name: str, charge_id: str, payload: str, amount: int,
                       currency: str = "XTR", recurring: bool = False) -> dict:
        """يفعّل VIP مرة وحدة لكل charge_id. يرجع {"new": هل انضافت الحين، "until": نهاية VIP}."""
        uid = int(uid)
        parsed = parse_payload(payload)
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise KingdomError("bad_request")
        now = self.clock()
        async with self.tx() as db:
            old = await db.one("SELECT status FROM zk2_payments WHERE charge_id=?", (charge_id,))
            until, sub = await self._vip_row(uid)
            if old is not None:                               # نفس الدفعة وصلت مرة ثانية
                return {"new": False, "until": until, "status": old[0]}
            plan = parsed[0] if parsed else ""
            ok = parsed is not None and currency == "XTR" and parsed[1] == uid
            granted = 0.0
            if ok:
                spec = C.VIP_PLANS[plan]
                base = max(until, now)
                new_until = base + spec["days"] * 86400       # تنضاف فوق الباقي (ولا يوم يضيع)
                granted = new_until - base
                await db.run("INSERT INTO zk2_players(uid, name, created, last_seen) VALUES(?,?,?,?) "
                             "ON CONFLICT(uid) DO NOTHING", (uid, (name or "لاعب")[:64], now, now))
                await db.run("UPDATE zk2_players SET vip_until=?, vip_sub=? WHERE uid=?",
                             (new_until, charge_id if spec["sub"] else sub, uid))
                until = new_until
            status = "paid" if ok else "unmatched"            # (دفعة ما نعرفها — تنحفظ للمراجعة/الاسترجاع)
            await db.run("INSERT INTO zk2_payments(uid, charge_id, payload, stars, status, at, granted) "
                         "VALUES(?,?,?,?,?,?,?)", (uid, charge_id, str(payload)[:128], int(amount), status, now, granted))
            await db.run("INSERT INTO zk2_ops(at, uid, action, data) VALUES(?,?,?,?)",
                         (now, uid, "vip_paid", db.dumps({"plan": plan, "stars": int(amount), "status": status,
                                                          "recurring": bool(recurring)})))
            k = await self._kingdom(uid)
            if k is not None and ok:
                await self._event(k["id"], "vip", {"plan": plan, "until": until}, now)
        return {"new": True, "until": until, "status": status, "plan": plan}

    async def vip_refunded(self, uid: int, charge_id: str) -> dict:
        """الاسترجاع: يشيل نفس المدة اللي عطتها الدفعة (مرة وحدة)."""
        now = self.clock()
        async with self.tx() as db:
            row = await db.one("SELECT uid, status, granted FROM zk2_payments WHERE charge_id=?", (charge_id,))
            if row is None:
                await db.run("INSERT INTO zk2_ops(at, uid, action, data) VALUES(?,?,?,?)",
                             (now, int(uid), "vip_refund_unknown", db.dumps({"charge": charge_id[:64]})))
                return {"found": False}
            owner, status, granted = row
            if status == "refunded":
                return {"found": True, "new": False}
            until, sub = await self._vip_row(owner)
            new_until = max(now, until - granted) if until > now else until
            await db.run("UPDATE zk2_players SET vip_until=?, vip_sub=? WHERE uid=?",
                         (new_until, "" if sub == charge_id else sub, owner))
            await db.run("UPDATE zk2_payments SET status='refunded', refunded_at=? WHERE charge_id=?", (now, charge_id))
            await db.run("INSERT INTO zk2_ops(at, uid, action, data) VALUES(?,?,?,?)",
                         (now, owner, "vip_refunded", db.dumps({"granted": granted})))
            return {"found": True, "new": True, "uid": owner, "until": new_until}

    async def vip_payment(self, charge_id: str) -> dict | None:
        async with self.lock:
            row = await self.store.one("SELECT uid, stars, status, at FROM zk2_payments WHERE charge_id=?", (charge_id,))
        return dict(zip(("uid", "stars", "status", "at"), row)) if row else None

    async def vip_revenue(self) -> dict:
        """ملخص للمطور: كم دفعة وكم نجمة (بدون بيانات شخصية)."""
        now = self.clock()
        async with self.lock:
            paid = await self.store.one("SELECT COUNT(*), COALESCE(SUM(stars),0) FROM zk2_payments WHERE status='paid'")
            refunded = await self.store.one(
                "SELECT COUNT(*), COALESCE(SUM(stars),0) FROM zk2_payments WHERE status='refunded'")
            month = await self.store.one(
                "SELECT COUNT(*), COALESCE(SUM(stars),0) FROM zk2_payments WHERE status='paid' AND at>=?",
                (now - 30 * 86400,))
            active = await self.store.one("SELECT COUNT(*) FROM zk2_players WHERE vip_until>?", (now,))
            other = await self.store.one("SELECT COUNT(*) FROM zk2_payments WHERE status NOT IN ('paid','refunded')")
        return {"paid": paid[0], "stars": paid[1], "refunded": refunded[0], "refunded_stars": refunded[1],
                "month": month[0], "month_stars": month[1], "active": active[0], "other": other[0]}
