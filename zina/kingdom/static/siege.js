/* مملكة زينا — ورشة الحصار: صنع المنجنيق والكبش ومدفع الحصار، الطابور (بمؤقتات حية)، الإلغاء والتسريع.
 * كل الأرقام من السيرفر (catalog.siege + kingdom.siege). هنا عرض وطلبات بس — app.js يعطينا أدواته عن طريق init(core). */
(function () {
  "use strict";
  let C = null;
  const G = { busy: false };
  const $ = (id) => document.getElementById(id);
  const cat = () => C.S.cat;
  const sg = () => (C.S.k && C.S.k.siege) || null;
  const vip = () => !!(C.S.k && C.S.k.vip && C.S.k.vip.active);
  const machine = (kind) => (cat().siege || []).find((m) => m.key === kind);
  const isOpen = () => !!document.querySelector("#sheet-body .siege");
  const TARGET = { defense_only: "الدفاعات بس", castle: "القلعة مباشرة", any: "أقرب مبنى", defense: "الدفاعات أول" };

  function art(kind, cls) {
    const has = (cat().troop_images || []).includes(kind), m = machine(kind);
    return has ? `<div class="${cls}" style="background-image:url('s/img/troop_${kind}.webp')"></div>` : `<div class="${cls} emoji">${m ? m.emoji : "🛠️"}</div>`;
  }
  function stored() { const s = sg(); return Object.values(s.machines).reduce((a, b) => a + b, 0); }
  function buildTime(m) { return m.time * (vip() ? cat().vip.speed : 1); }
  function lvl(m) { const s = sg(); return m.levels[Math.min(s.level, m.levels.length) - 1]; }

  // ─────────── الرسم ───────────
  function header() {
    const s = sg(), used = stored() + s.queue.length;
    return `<div class="a-cap"><div class="a-cap-top"><b>🛠️ ورشة الحصار ${s.workshop ? `• مستوى ${s.workshop}` : ""}</b>
      <span><b>${used}</b> / ${s.holds} آلة</span></div>
      <div class="a-cap-bar"><span class="u" style="width:${Math.min(100, stored() / Math.max(1, s.holds) * 100)}%"></span><span class="q" style="width:${Math.min(100, s.queue.length / Math.max(1, s.holds) * 100)}%"></span></div>
      <p class="a-hint">بكل هجوم تنزل <b>${s.per_attack}</b> ${s.per_attack > 1 ? "آلات" : "آلة"}${vip() ? " 👑" : ` — <a href="#" data-gact="vip">VIP ينزل ${s.per_attack + cat().vip.siege_extra}</a>`}. مستوى الآلات = مستوى الورشة (${s.level}).</p></div>`;
  }
  function ready() {
    const s = sg();
    const have = (cat().siege || []).filter((m) => s.machines[m.key] > 0);
    if (!have.length) return "";
    return `<div class="a-ready">${have.map((m) => `<div class="chip">${art(m.key, "c-art")}<span class="c-n">×${s.machines[m.key]}</span><span class="c-lv">${s.level}</span></div>`).join("")}</div>`;
  }
  function queueBox() {
    const s = sg();
    if (!s.queue.length) return "";
    const t = C.now(), gems = C.speedupGems(s.queue[s.queue.length - 1].end - t);
    const rows = s.queue.map((q, i) => {
      const m = machine(q.kind), head = i === 0;
      return `<div class="q-item ${head ? "head" : ""}">${art(q.kind, "q-art")}<div class="q-txt"><b>${C.esc(m ? m.name : q.kind)}</b>
        <small class="q-time g-time" data-end="${q.end}">${C.fmtTime(q.end - t)}</small>
        ${head ? `<div class="q-bar"><span class="g-bar" data-start="${q.start}" data-end="${q.end}" style="width:0%"></span></div>` : ""}</div>
        <button class="q-x" data-gact="cancel" data-qid="${q.id}" aria-label="إلغاء">✕</button></div>`;
    }).join("");
    return `<div class="a-queue"><div class="a-sec"><b>⏳ تحت الصنع</b><button class="mini-btn gem" data-gact="speedup"><span class="g-gems">💎 ${gems}</span> إنهاء الكل</button></div>${rows}</div>`;
  }
  function cards() {
    const s = sg();
    const full = stored() + s.queue.length >= s.holds;
    return `<div class="troops">${(cat().siege || []).map((m) => {
      const lock = s.workshop < m.unlock, l = lvl(m);
      return `<div class="tcard ${lock ? "locked" : ""} ${!lock && full ? "full" : ""}" data-machine="${m.key}">
        <button class="t-info" data-gact="info" data-kind="${m.key}" aria-label="معلومات">i</button>
        <span class="t-lv">مستوى ${Math.min(s.level, m.levels.length)}</span>${art(m.key, "t-art")}
        <b>${C.esc(m.name)}</b>
        <span class="t-meta"><span>🎯${C.esc(TARGET[m.target] || "")}</span><span>⏱${C.fmtTime(buildTime(m))}</span></span>
        <span class="price">${C.costHTML("gold", l.cost)}</span>
        ${lock ? `<div class="lock">🔒 ورشة مستوى ${m.unlock}</div>` : ""}
      </div>`;
    }).join("")}</div>`;
  }
  function body() {
    const s = sg();
    if (!s || !s.workshop) {
      return `<div class="siege"><h2>🛠️ ورشة الحصار</h2>
        <p class="sub">آلات الحصار تهد القلاع القوية: <b>المنجنيق</b> يضرب المدافع والأبراج من أبعد من مداها، و<b>الكبش</b> يكسر الأسوار ويروح للقلعة، و<b>مدفع الحصار</b> يهد أي مبنى.</p>
        <p class="a-empty">ابنِ «ورشة الحصار» من زر 🛠️ بناء (تفتح بقلعة مستوى ٢).</p>${ready()}</div>`;
    }
    return `<div class="siege"><h2>🛠️ ورشة الحصار</h2>${header()}${ready()}${queueBox()}
      <div class="a-sec"><b>🛠️ اصنع آلة</b><small>اضغط على البطاقة = آلة وحدة</small></div>${cards()}</div>`;
  }
  function render() {
    const card = document.querySelector(".sheet-card"), top = card ? card.scrollTop : 0;
    C.sheet(body());
    if (card) card.scrollTop = top;
    tick();
  }
  function open() { if (!sg()) return; C.deselect(); render(); }

  function infoSheet(kind) {
    const m = machine(kind), s = sg(), l = lvl(m);
    C.sheet(`<div class="siege">${art(kind, "info-art troop")}<h2>${C.esc(m.name)}</h2><p class="sub">${C.esc(m.desc)}</p>
      <ul class="stats"><li><span>المستوى</span><b>${Math.min(s.level, m.levels.length)} / ${m.levels.length} (مستوى الورشة)</b></li>
      <li><span>الصحة</span><b>${C.fmt(l.hp)}${vip() ? ` <small>(+${Math.round(cat().vip.power * 100)}٪ 👑)</small>` : ""}</b></li>
      <li><span>الضرر بالثانية</span><b>${C.fmt(l.dps)}</b></li>
      <li><span>المدى</span><b>${m.range} مربع</b></li><li><span>الهدف</span><b>${C.esc(TARGET[m.target] || "")}</b></li>
      <li><span>القدرة</span><b>${C.esc(m.ability)}</b></li>
      ${m.wall > 1 ? `<li><span>على الأسوار</span><b>×${m.wall}</b></li>` : ""}
      ${m.armor ? `<li><span>الدرع</span><b>${Math.round(m.armor * 100)}٪</b></li>` : ""}
      <li><span>وقت الصنع</span><b>${C.fmtTime(buildTime(m))}</b></li>
      <li><span>التكلفة</span><b>${C.costHTML("gold", l.cost)}</b></li><li><span>يفتح بـ</span><b>ورشة مستوى ${m.unlock}</b></li></ul>
      <div class="row-btns"><button class="btn ghost" data-gact="back">رجوع</button></div></div>`);
  }

  // ─────────── الطلبات ───────────
  async function send(action, body, after) {
    if (G.busy) return null;
    G.busy = true;
    try {
      const res = await C.api(action, Object.assign({ rid: C.rid() }, body || {}), true);
      C.apply(res);
      if (after) after(res);
      return res;
    } catch (e) { C.fail(e); return null; } finally { G.busy = false; }
  }
  function pop(kind) {
    const card = document.querySelector(`.tcard[data-machine="${kind}"]`);
    if (!card) return;
    card.classList.remove("pop"); void card.offsetWidth; card.classList.add("pop");
    const f = document.createElement("span"); f.className = "t-plus"; f.textContent = "+1"; card.appendChild(f);
    setTimeout(() => f.remove(), 800);
  }
  async function build(kind) {
    const m = machine(kind), s = sg(), l = lvl(m);
    if (s.workshop < m.unlock) { C.toast(`🔒 ${m.name} يفتح بورشة مستوى ${m.unlock}`); return; }
    if (stored() + s.queue.length >= s.holds) { C.toast("❌ " + C.reasonText({ reason: "siege_full", holds: s.holds }), "bad"); C.haptic("bad"); return; }
    if (C.S.k.res.gold < l.cost) { C.toast("❌ " + C.reasonText({ reason: "not_enough", res: "gold", need: l.cost - C.S.k.res.gold }), "bad"); C.haptic("bad"); return; }
    pop(kind); C.haptic("light");
    await send("build_siege", { kind }, () => {
      const ws = C.S.k.buildings.find((b) => b.kind === "siege_workshop");
      if (ws && C.village()) C.village().effect(ws.id, "upgrade");
      C.toast(`🛠️ بدأ صنع ${m.name}`, "good");
    });
  }
  async function act(name, el) {
    switch (name) {
      case "info": infoSheet(el.dataset.kind); return;
      case "back": render(); return;
      case "vip": if (window.ZKVip) window.ZKVip.open(); return;
      case "cancel":
        await send("cancel_siege", { id: Number(el.dataset.qid) }, (res) => { C.toast(`انلغى — رجع لك ${C.fmt(res.refund.gold)} ذهب`); C.haptic("medium"); });
        return;
      case "speedup": {
        const s = sg(), gems = C.speedupGems(s.queue.length ? s.queue[s.queue.length - 1].end - C.now() : 0);
        if (C.S.k.res.gems < gems) { C.toast("❌ جواهرك ما تكفي", "bad"); return; }
        await send("speedup_siege", { max_gems: gems });
        return;
      }
      default:
    }
  }

  // ─────────── لوحة المبنى + المؤقت ───────────
  function panelLines(b) {
    const s = sg();
    if (!s || b.kind !== "siege_workshop" || b.level < 1) return [];
    const out = [`الآلات: <b>${stored()}</b> / ${s.holds} • بكل هجوم ${s.per_attack}`];
    if (s.queue.length) out.push(`⏳ يصنع ${s.queue.length} • باقي ${C.fmtTime(s.queue[s.queue.length - 1].end - C.now())}`);
    return out;
  }
  function panelAction(b) {
    return b.kind === "siege_workshop" && b.level >= 1 ? `<button class="act up" data-act="siege_open"><i>🛠️</i>الآلات</button>` : "";
  }
  function tick() {
    const s = sg();
    if (!s || !isOpen()) return;
    const t = C.now();
    document.querySelectorAll("#sheet-body .g-time").forEach((el) => { el.textContent = C.fmtTime(Number(el.dataset.end) - t); });
    document.querySelectorAll("#sheet-body .g-bar").forEach((el) => {
      const a = Number(el.dataset.start), z = Number(el.dataset.end);
      el.style.width = Math.max(0, Math.min(1, (t - a) / Math.max(1, z - a))) * 100 + "%";
    });
    const g = document.querySelector("#sheet-body .g-gems");
    if (g && s.queue.length) g.textContent = "💎 " + C.speedupGems(s.queue[s.queue.length - 1].end - t);
  }
  function nextDue() { const s = sg(); return s && s.queue.length ? s.queue[0].end : null; }
  function onState() { if (isOpen()) render(); }
  function celebrate(d) {
    if (d.job !== "siege") return false;
    const what = Object.entries(d.machines).map(([k, n]) => `${n} ${machine(k) ? machine(k).name : k}`).join(" و ");
    const ws = C.S.k && C.S.k.buildings.find((b) => b.kind === "siege_workshop"), v = C.village();
    if (ws && v) { v.effect(ws.id, "done"); v.floatText(ws.id, "🛠️ +" + Object.values(d.machines).reduce((a, b) => a + b, 0), "#ffd43b", true); }
    C.toast(`🛠️ جاهز: ${what}`, "good");
    return true;
  }

  function init(core) {
    C = core;
    $("sheet-body").addEventListener("click", (e) => {
      if (!isOpen()) return;
      const btn = e.target.closest("[data-gact]");
      if (btn) { e.preventDefault(); if (!btn.disabled) act(btn.dataset.gact, btn); return; }
      const card = e.target.closest(".tcard[data-machine]");
      if (card) build(card.dataset.machine);
    });
  }
  window.ZKSiege = { init, open, isOpen, render, tick, nextDue, onState, celebrate, panelLines, panelAction };
})();
