/* مملكة زينا — VIP (يندفع بنجوم تلجرام ⭐ الحقيقية).
 * الشراء: السيرفر يرجع رابط فاتورة نجوم ← Telegram.WebApp.openInvoice ← تلجرام تتولى الدفع كله.
 * التفعيل يصير بالسيرفر بس بعد ما توصل دفعة حقيقية للبوت (successful_payment) — هنا نعرض وننتظر الحالة.
 */
(function () {
  "use strict";
  let C = null;
  const P = { busy: false, wait: 0 };
  const $ = (id) => document.getElementById(id);
  const cat = () => C.S.cat;
  const vipState = () => (C.S.k && C.S.k.vip) || { active: false, until: 0, sub: false };
  const isOpen = () => !!document.querySelector("#sheet-body .vip");

  function daysLeft() { const v = vipState(); return v.active ? Math.max(1, Math.ceil((v.until - C.now()) / 86400)) : 0; }
  function body() {
    const v = vipState(), spec = cat().vip || { plans: [], perks: [] };
    const perks = spec.perks.map(([e, t, d]) => `<li><i>${e}</i><div><b>${C.esc(t)}</b><small>${C.esc(d)}</small></div></li>`).join("");
    const plans = spec.plans.map((p) => `<button class="btn ${p.sub ? "" : "gold"} big vip-buy" data-vact="buy" data-plan="${p.key}">
        ${p.sub ? "🔁" : "👑"} ${C.esc(p.sub ? "اشتراك شهري (يتجدد)" : "٣٠ يوم")} <small>⭐ ${C.fmt(p.stars)}</small></button>`).join("");
    const state = v.active
      ? `<div class="vip-on"><b>👑 VIP شغال</b><span>باقي <b class="vip-days">${daysLeft()}</b> يوم${v.sub ? " • اشتراك يتجدد" : ""}</span></div>`
      : `<p class="sub">ادعم المملكة وخذ قوة أكبر — الدفع بنجوم تلجرام ⭐ ويتفعّل أول ما توصل الدفعة.</p>`;
    return `<div class="vip"><div class="vip-crown">👑</div><h2>VIP مملكة زينا</h2>${state}
      <ul class="vip-perks">${perks}</ul>
      ${plans}
      ${P.wait ? `<p class="vip-wait">⏳ ننتظر تأكيد الدفع من تلجرام…</p>` : ""}
      <p class="b-rules">${v.active ? "تقدر تمدد قبل لا يخلص — المدة تنضاف فوق الباقي. " : ""}الاشتراك الشهري تلغيه بأي وقت من تلجرام. ما فيه صناديق حظ. مشكلة بالدفع؟ اكتب /paysupport بخاص البوت • الشروط /terms</p></div>`;
  }
  function render() { C.sheet(body()); }
  function open() { if (!C.S.k) return; C.deselect(); render(); }

  async function buy(plan) {
    if (P.busy) return;
    P.busy = true;
    try {
      const res = await C.api("vip_invoice", { rid: C.rid(), plan }, true);
      const tg = window.Telegram && window.Telegram.WebApp;
      if (tg && tg.openInvoice) {
        tg.openInvoice(res.link, (status) => {
          if (status === "paid") { P.wait = Date.now(); P.before = vipState().until || 0; C.haptic("ok"); if (isOpen()) render(); poll(0); }
          else if (status === "failed") C.toast("❌ ما تم الدفع — جرّب مرة ثانية", "bad");
        });
      } else {
        window.open(res.link, "_blank");
      }
    } catch (e) { C.fail(e); } finally { P.busy = false; }
  }
  async function poll(n) {                         // التفعيل يجي من البوت (successful_payment) ← نتابع الحالة شوي
    try { await C.refresh(); } catch (_) { /* المحاولة الجاية */ }
    if (vipState().active && vipState().until > (P.before || 0)) { done(); return; }
    if (n < 10) setTimeout(() => poll(n + 1), 1500);
    else { P.wait = 0; if (isOpen()) render(); C.toast("⏳ الدفع وصل تلجرام — VIP بيتفعّل خلال ثواني (لو تأخر اكتب /paysupport)"); }
  }
  function done() {
    P.wait = 0;
    C.toast("👑 تفعّل VIP — شكراً لدعمك!", "good"); C.haptic("heavy");
    const c = document.querySelector("#village");
    if (c && C.village()) { const r = c.getBoundingClientRect(); C.village().spawnAt("confetti", r.width / 2, r.height / 3, 70); }
    if (isOpen()) render();
  }

  function onState() {
    const v = vipState(), el = $("btn-vip");
    if (el) { el.classList.toggle("on", v.active); el.textContent = v.active ? `👑 VIP • ${daysLeft()} يوم` : "👑 VIP"; }
    const name = $("k-name");
    if (name) name.classList.toggle("vip", v.active);
    if (isOpen() && !P.wait) render();
  }

  function init(core) {
    C = core;
    const btn = $("btn-vip");
    if (btn) btn.addEventListener("click", () => { C.haptic("light"); open(); });
    $("sheet-body").addEventListener("click", (e) => {
      if (!isOpen()) return;
      const b = e.target.closest("[data-vact]");
      if (b && b.dataset.vact === "buy") buy(b.dataset.plan);
    });
  }
  window.ZKVip = { init, open, isOpen, onState, active: () => vipState().active };
})();
