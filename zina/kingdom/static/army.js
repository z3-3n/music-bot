/* مملكة زينا — شاشة الجيش (المرحلة 2): التدريب والطابور، المختبر، التشكيلات.
 * كل الأرقام من السيرفر (catalog + kingdom.army). هنا عرض وطلبات بس — app.js يعطينا أدواته عن طريق init(core). */
(function () {
  "use strict";
  let C = null;                                   // أدوات app.js
  const A = { tab: "train", edit: null, confirm: null, confirmTimer: 0 };
  const $ = (id) => document.getElementById(id);

  // ─────────── أدوات ───────────
  const cat = () => C.S.cat;
  const army = () => (C.S.k && C.S.k.army) || null;
  const troop = (kind) => (cat().troops || []).find((t) => t.key === kind);
  const tlvl = (kind, level) => troop(kind).levels[level - 1] || null;
  const mine = (kind) => army().troops[kind] || { level: 1, count: 0 };
  const unlocked = (kind) => army().barracks >= troop(kind).unlock;
  function troopArt(kind, cls) {
    const has = (cat().troop_images || []).includes(kind);
    const t = troop(kind);
    return has ? `<div class="${cls}" style="background-image:url('s/img/troop_${kind}.webp')"></div>`
      : `<div class="${cls} emoji">${t ? t.emoji : "⚔️"}</div>`;
  }
  function freeSpace() { const a = army(); return a.capacity - a.used - a.queued; }
  function isOpen() { return !!document.querySelector("#sheet-body .army"); }
  function queueTimes() {                          // نهاية كل عنصر بالطابور (بتوقيت السيرفر)
    const a = army(), out = [];
    let t = a.since;
    for (const q of a.queue) { t += q.count * q.each; out.push(t); }
    return out;
  }
  function queueLeft() {
    const a = army();
    if (!a.queue.length) return 0;
    const ends = queueTimes();
    return Math.max(0, ends[ends.length - 1] - C.now());
  }

  // ─────────── الرسم ───────────
  function header() {
    const a = army(), cap = Math.max(1, a.capacity);
    const usedPct = Math.min(100, a.used / cap * 100), qPct = Math.min(100 - usedPct, a.queued / cap * 100);
    return `<div class="a-cap">
      <div class="a-cap-top"><b>🏕️ جيشك</b><span><b>${C.fmt(a.used)}</b> / ${C.fmt(a.capacity)}${a.queued ? ` <small>(+${C.fmt(a.queued)} بالتدريب)</small>` : ""}</span></div>
      <div class="a-cap-bar"><span class="u" style="width:${usedPct}%"></span><span class="q" style="width:${qPct}%"></span></div>
    </div>`;
  }
  function tabs() {
    const list = [["train", "⚔️ تدريب"], ["lab", "⚗️ المختبر"], ["presets", "📋 التشكيلات"]];
    return `<div class="tabs">${list.map(([k, n]) => `<button class="tab ${A.tab === k ? "on" : ""}" data-atab="${k}">${n}</button>`).join("")}</div>`;
  }
  function readyRow() {
    const a = army();
    const have = (cat().troops || []).filter((t) => mine(t.key).count > 0);
    if (!have.length) return `<p class="a-empty">ما عندك جنود جاهزين للحين — درّب من تحت 👇</p>`;
    return `<div class="a-ready">${have.map((t) => {
      const m = mine(t.key), armed = A.confirm === t.key;
      return `<div class="chip">${troopArt(t.key, "c-art")}<span class="c-n">×${C.fmt(m.count)}</span><span class="c-lv">${m.level}</span>
        <button class="c-x ${armed ? "armed" : ""}" data-aact="dismiss" data-troop="${t.key}" aria-label="تسريح">${armed ? "تأكيد؟" : "−"}</button></div>`;
    }).join("")}</div>${a.used ? `<p class="a-hint">الجيش الجاهز تستخدمه بالهجوم ⚔️ (زر «هجوم» تحت). «−» تسرّح جندي (بدون استرجاع).</p>` : ""}`;
  }
  function queueBox() {
    const a = army();
    if (!a.queue.length) return "";
    const ends = queueTimes(), t = C.now();
    const rows = a.queue.map((q, i) => {
      const head = i === 0, start = head ? a.since : null;
      const pct = head ? Math.max(0, Math.min(1, (t - start) / q.each)) : 0;
      const tr = troop(q.kind);
      return `<div class="q-item ${head ? "head" : ""}" data-qid="${q.id}">
        ${troopArt(q.kind, "q-art")}<div class="q-txt"><b>${C.esc(tr.name)} ×${q.count}</b>
        <small class="q-time" data-end="${ends[i]}">${C.fmtTime(ends[i] - t)}</small>
        ${head ? `<div class="q-bar"><span style="width:${pct * 100}%"></span></div>` : ""}</div>
        <button class="q-x" data-aact="untrain" data-qid="${q.id}" aria-label="إلغاء">✕</button></div>`;
    }).join("");
    const gems = C.speedupGems(queueLeft());
    return `<div class="a-queue"><div class="a-sec"><b>🎯 طابور الثكنة</b>
      <button class="mini-btn gem" data-aact="speedup_train"><span class="q-gems">💎 ${gems}</span> إنهاء الكل</button></div>${rows}</div>`;
  }
  function trainTab() {
    const a = army();
    if (a.barracks < 1) return `<p class="note">⚔️ ابنِ <b>الثكنة</b> أول (من «بناء» ← الجيش) عشان تدرّب جنود.${a.capacity ? "" : " وتحتاج <b>معسكر جيش</b> يسكن فيه الجنود."}</p>`;
    if (a.capacity < 1) return `<p class="note">⛺ تحتاج <b>معسكر جيش</b> جاهز يسكن فيه الجنود — ابنه من «بناء».</p>`;
    const free = freeSpace();
    const cards = (cat().troops || []).map((t) => {
      const m = mine(t.key), l = tlvl(t.key, m.level), lock = !unlocked(t.key);
      const noRoom = !lock && t.housing > free;
      return `<div class="tcard ${lock ? "locked" : ""} ${noRoom ? "full" : ""}" data-troop="${t.key}">
        <button class="t-info" data-aact="info" data-troop="${t.key}" aria-label="معلومات">i</button>
        <span class="t-lv">مستوى ${m.level}</span>${troopArt(t.key, "t-art")}
        <b>${C.esc(t.name)}</b>
        <span class="t-meta"><span>🏠${t.housing}</span><span>⏱${C.fmtTime(t.time)}</span></span>
        <span class="price">${C.costHTML("elixir", l.train)}</span>
        ${lock ? `<div class="lock">🔒 ثكنة مستوى ${t.unlock}</div>` : `<button class="t-5" data-aact="train5" data-troop="${t.key}">×5</button>`}
      </div>`;
    }).join("");
    return `${readyRow()}${queueBox()}<div class="a-sec"><b>🛡️ درّب</b><small>اضغط الجندي = واحد • المكان الفاضي: ${C.fmt(Math.max(0, free))}</small></div>
      <div class="troops">${cards}</div>`;
  }
  function labTab() {
    const a = army(), lab = C.S.k.buildings.find((b) => b.kind === "laboratory");
    if (!lab || a.lab < 1) {
      const unlock = (C.S.kinds.laboratory || {}).unlock || 3;
      return `<p class="note">⚗️ <b>المختبر</b> يطوّر جنودك (صحة وضرر أعلى لكل الجنود من نفس النوع). ${C.S.k.castle >= unlock ? "ابنه من «بناء» ← الجيش." : `يفتح بقلعة مستوى ${unlock}.`}</p>`;
    }
    const r = a.research, t = C.now();
    let box = "";
    if (r) {
      const pct = Math.max(0, Math.min(1, (t - r.start) / Math.max(1, r.end - r.start)));
      box = `<div class="a-research">${troopArt(r.kind, "q-art")}<div class="q-txt"><b>يطوّر ${C.esc(troop(r.kind).name)} ← مستوى ${r.level}</b>
        <small class="r-time">${C.fmtTime(r.end - t)}</small><div class="q-bar purple"><span class="r-bar" style="width:${pct * 100}%"></span></div></div>
        <div class="r-btns"><button class="mini-btn gem" data-aact="speedup_research"><span class="r-gems">💎 ${C.speedupGems(r.end - t)}</span></button>
        <button class="mini-btn red" data-aact="cancel_research">إلغاء</button></div></div>`;
    }
    const rows = (cat().troops || []).map((tr) => {
      const m = mine(tr.key), cur = tlvl(tr.key, m.level), nxt = tlvl(tr.key, m.level + 1);
      let why = "";
      if (!unlocked(tr.key)) why = `🔒 ثكنة مستوى ${tr.unlock}`;
      else if (!nxt) why = "✔️ أعلى مستوى";
      else if (a.lab < nxt.lab) why = `يحتاج مختبر مستوى ${nxt.lab}`;
      else if (r) why = r.kind === tr.key ? "⏳ يتطور الحين" : "المختبر مشغول";
      else if (lab.job) why = "المختبر يتطور الحين";
      else if (C.S.k.res.elixir < nxt.research) why = `ينقصك ${C.fmt(nxt.research - C.S.k.res.elixir)} إكسير`;
      const stat = (label, key) => (cur[key] ? `<span>${label} ${C.fmt(cur[key])}${nxt && nxt[key] !== cur[key] ? ` <i class="up">← ${C.fmt(nxt[key])}</i>` : ""}</span>` : "");
      return `<div class="lab-row ${why && !nxt ? "max" : ""}">${troopArt(tr.key, "q-art")}
        <div class="q-txt"><b>${C.esc(tr.name)} <small>مستوى ${m.level}</small></b>
          <div class="l-stats">${stat("❤️", "hp")}${stat("⚔️", "dps")}${stat("💚", "heal")}</div>
          ${nxt ? `<small class="l-cost">${C.costHTML("elixir", nxt.research)} • ⏱ ${C.fmtTime(nxt.rtime)}</small>` : ""}</div>
        <button class="mini-btn up" data-aact="research" data-troop="${tr.key}" ${why ? "disabled" : ""}>${why ? C.esc(why) : "⬆️ طوّر"}</button></div>`;
    }).join("");
    return `<p class="sub">مختبر مستوى ${a.lab} — كل مستوى بحث يرفع صحة وضرر الجندي (حتى الجنود الجاهزين). بحث واحد بنفس الوقت.</p>${box}<div class="lab-list">${rows}</div>`;
  }
  function presetsTab() {
    const a = army(), slots = (cat().army && cat().army.presets) || 3;
    const cards = [];
    for (let i = 0; i < slots; i++) {
      const p = a.presets.find((x) => x.slot === i);
      if (!p) {
        cards.push(`<div class="preset empty"><b>تشكيلة ${i + 1}</b><p>فاضية</p>
          <div class="row-btns"><button class="btn ghost" data-aact="edit" data-slot="${i}">✏️ جهّز تشكيلة</button></div></div>`);
        continue;
      }
      const h = Object.entries(p.army).reduce((s, [k, n]) => s + (troop(k) ? troop(k).housing * n : 0), 0);
      const chips = Object.entries(p.army).map(([k, n]) => `<span class="p-chip">${troopArt(k, "p-art")}×${n}</span>`).join("");
      cards.push(`<div class="preset"><div class="a-sec"><b>${C.esc(p.name)}</b><small>🏠 ${h}/${a.capacity}</small></div>
        <div class="p-chips">${chips}</div>
        <div class="row-btns"><button class="btn ghost" data-aact="edit" data-slot="${i}">✏️ تعديل</button>
        <button class="btn green" data-aact="train_preset" data-slot="${i}">⚔️ درّب الناقص</button></div></div>`);
    }
    return `<p class="sub">احفظ تشكيلة جيشك المفضلة — زر واحد يدرّب الناقص منها بس (اللي جاهز أو بالطابور ما يتكرر).</p>${cards.join("")}`;
  }
  function editor() {
    const e = A.edit, a = army();
    const used = Object.entries(e.army).reduce((s, [k, n]) => s + troop(k).housing * n, 0);
    const rows = (cat().troops || []).map((t) => {
      const n = e.army[t.key] || 0, lock = !unlocked(t.key);
      return `<div class="ed-row ${lock ? "locked" : ""}">${troopArt(t.key, "q-art")}<div class="q-txt"><b>${C.esc(t.name)}</b><small>🏠${t.housing}${lock ? ` • 🔒 ثكنة ${t.unlock}` : ""}</small></div>
        <div class="stepper"><button data-aact="ed-" data-troop="${t.key}" ${n ? "" : "disabled"}>−</button><b>${n}</b>
        <button data-aact="ed+" data-troop="${t.key}" ${used + t.housing > a.capacity ? "disabled" : ""}>+</button></div></div>`;
    }).join("");
    return `<div class="army"><h2>✏️ تشكيلة ${e.slot + 1}</h2>
      <label class="field"><span>الاسم</span><input id="ed-name" maxlength="16" value="${C.esc(e.name)}" placeholder="مثال: هجوم العمالقة"></label>
      <div class="a-sec"><b>الجنود</b><small class="${used > a.capacity ? "cost-bad" : ""}">🏠 ${used} / ${a.capacity}</small></div>
      <div class="ed-list">${rows}</div>
      <div class="row-btns"><button class="btn ghost" data-aact="ed-back">رجوع</button>
      ${a.presets.some((p) => p.slot === e.slot) ? `<button class="btn red" data-aact="ed-del">حذف</button>` : ""}
      <button class="btn green" data-aact="ed-save">💾 حفظ</button></div></div>`;
  }
  function body() {
    if (A.edit) return editor();
    const content = A.tab === "lab" ? labTab() : A.tab === "presets" ? presetsTab() : trainTab();
    return `<div class="army"><h2>⚔️ الجيش</h2>${header()}${tabs()}<div class="a-body">${content}</div></div>`;
  }
  function render() {
    const card = document.querySelector(".sheet-card"), top = card ? card.scrollTop : 0;
    const name = $("ed-name");
    if (A.edit && name) A.edit.name = name.value;
    C.sheet(body());
    if (card) card.scrollTop = top;
  }
  function open(tab) {
    if (!army()) return;
    A.tab = tab || A.tab; A.edit = null; A.confirm = null;
    C.deselect();
    render();
  }

  function infoSheet(kind) {
    const t = troop(kind), m = mine(kind), l = tlvl(kind, m.level);
    const target = { any: "أقرب هدف", defense: "الدفاعات أول", troops: "جنودك (علاج)" }[t.target] || t.target;
    C.sheet(`<div class="army">${troopArt(kind, "info-art troop")}<h2>${C.esc(t.name)}</h2><p class="sub">${C.esc(t.desc)}</p>
      <ul class="stats"><li><span>المستوى</span><b>${m.level} / ${t.levels.length}</b></li>
      <li><span>الصحة</span><b>${C.fmt(l.hp)}</b></li>
      ${l.dps ? `<li><span>الضرر بالثانية</span><b>${C.fmt(l.dps)}</b></li>` : ""}
      ${l.heal ? `<li><span>العلاج بالثانية</span><b>${C.fmt(l.heal)}</b></li>` : ""}
      <li><span>الهدف</span><b>${C.esc(target)}</b></li><li><span>القدرة</span><b>${C.esc(t.ability)}</b></li>
      <li><span>السكن</span><b>🏠 ${t.housing}</b></li><li><span>وقت التدريب</span><b>${C.fmtTime(t.time)}</b></li>
      <li><span>تكلفة التدريب</span><b>${C.costHTML("elixir", l.train)}</b></li>
      <li><span>يفتح بـ</span><b>ثكنة مستوى ${t.unlock}</b></li></ul>
      <div class="row-btns"><button class="btn ghost" data-aact="back">رجوع</button></div></div>`);
  }

  // ─────────── الطلبات ───────────
  async function send(action, body, after) {
    try {
      const res = await C.api(action, Object.assign({ rid: C.rid() }, body || {}), true);
      C.apply(res);
      if (after) after(res);
      return res;
    } catch (e) { C.fail(e); return null; }
  }
  function pop(kind, text) {
    const card = document.querySelector(`.tcard[data-troop="${kind}"]`);
    if (!card) return;
    card.classList.remove("pop"); void card.offsetWidth; card.classList.add("pop");
    const f = document.createElement("span"); f.className = "t-plus"; f.textContent = text; card.appendChild(f);
    setTimeout(() => f.remove(), 800);
  }
  async function train(kind, count) {
    const t = troop(kind), m = mine(kind), l = tlvl(kind, m.level);
    if (!unlocked(kind)) { C.toast(`🔒 ${t.name} يفتح بثكنة مستوى ${t.unlock}`); return; }
    const free = freeSpace();
    count = Math.min(count, Math.floor(free / t.housing));
    if (count < 1) { C.toast("❌ " + C.reasonText({ reason: "housing", free: Math.max(0, free), need: t.housing }), "bad"); C.haptic("bad"); return; }
    if (C.S.k.res.elixir < l.train * count) {
      C.toast("❌ " + C.reasonText({ reason: "not_enough", res: "elixir", need: l.train * count - C.S.k.res.elixir }), "bad"); C.haptic("bad"); return;
    }
    if (A.busy) return;
    A.busy = true;
    pop(kind, `+${count}`); C.haptic("light");
    try { await send("train", { kind, count }); } finally { A.busy = false; }
  }
  async function act(name, el) {
    const kind = el.dataset.troop, slot = el.dataset.slot != null ? Number(el.dataset.slot) : null;
    switch (name) {
      case "info": infoSheet(kind); return;
      case "back": render(); return;
      case "train5": await train(kind, 5); return;
      case "untrain": {
        const qid = Number(el.dataset.qid);
        await send("untrain", { id: qid }, (res) => { C.toast(`انلغى — رجع لك ${C.fmt(res.refund.elixir)} إكسير`); C.haptic("medium"); });
        return;
      }
      case "speedup_train": {
        const gems = C.speedupGems(queueLeft());
        if (C.S.k.res.gems < gems) { C.toast("❌ جواهرك ما تكفي", "bad"); return; }
        await send("speedup_train", { max_gems: gems });
        return;
      }
      case "dismiss": {
        if (A.confirm !== kind) {
          A.confirm = kind; clearTimeout(A.confirmTimer);
          A.confirmTimer = setTimeout(() => { A.confirm = null; if (isOpen() && !A.edit) render(); }, 3000);
          render(); return;
        }
        A.confirm = null;
        await send("dismiss", { kind, count: 1 }, () => C.toast(`تسرّح ${troop(kind).name} واحد`));
        return;
      }
      case "research":
        await send("research", { kind }, (res) => {
          C.toast(`⚗️ بدأ تطوير ${troop(kind).name} لمستوى ${res.level}`, "good"); C.haptic("medium");
          const lab = C.S.k.buildings.find((b) => b.kind === "laboratory"); if (lab) C.village().effect(lab.id, "upgrade");
        });
        return;
      case "speedup_research": {
        const r = army().research; if (!r) return;
        const gems = C.speedupGems(r.end - C.now());
        if (C.S.k.res.gems < gems) { C.toast("❌ جواهرك ما تكفي", "bad"); return; }
        await send("speedup_research", { max_gems: gems });
        return;
      }
      case "cancel_research":
        await send("cancel_research", {}, (res) => C.toast(`انلغى البحث — رجع لك ${C.fmt(res.refund.elixir)} إكسير`));
        return;
      case "train_preset":
        await send("train_preset", { slot }, (res) => {
          const what = Object.entries(res.queued).map(([k, n]) => `${n} ${troop(k).name}`).join(" و ");
          C.toast(`⚔️ بالطابور: ${what}`, "good"); C.haptic("medium");
        });
        return;
      case "edit": {
        const p = army().presets.find((x) => x.slot === slot);
        let base = p ? Object.assign({}, p.army) : {};
        if (!p) {                                   // جديدة ← نبدأ من الجيش الحالي (الجاهز + الطابور)
          for (const t of cat().troops) { const n = mine(t.key).count; if (n) base[t.key] = n; }
          for (const q of army().queue) base[q.kind] = (base[q.kind] || 0) + q.count;
        }
        A.edit = { slot, name: p ? p.name : `تشكيلة ${slot + 1}`, army: base };
        render(); return;
      }
      case "ed+": case "ed-": {
        const n = (A.edit.army[kind] || 0) + (name === "ed+" ? 1 : -1);
        if (n > 0) A.edit.army[kind] = n; else delete A.edit.army[kind];
        C.haptic("light"); render(); return;
      }
      case "ed-back": A.edit = null; render(); return;
      case "ed-del":
        await send("save_preset", { slot: A.edit.slot, army: {} }, () => { A.edit = null; A.tab = "presets"; render(); C.toast("انحذفت التشكيلة"); });
        return;
      case "ed-save": {
        const name = ($("ed-name") || {}).value || A.edit.name;
        const e = A.edit;
        await send("save_preset", { slot: e.slot, name, army: e.army }, (res) => {
          A.edit = null; A.tab = "presets"; render();
          C.toast(res.deleted ? "انحذفت التشكيلة (فاضية)" : `💾 انحفظت «${res.name}»`, "good");
        });
        return;
      }
      default:
    }
  }

  // ─────────── للوحة المبنى بالقرية ───────────
  function panelLines(b) {
    const a = army(); if (!a || b.level < 1) return [];
    const out = [];
    if (b.kind === "barracks") {
      const names = (cat().troops || []).filter((t) => t.unlock <= b.level).map((t) => t.name).join("، ");
      out.push(`يدرّب: ${C.esc(names)}`);
      if (a.queue.length) out.push(`🎯 بالطابور ${a.queue.reduce((s, q) => s + q.count, 0)} • باقي ${C.fmtTime(queueLeft())}`);
    }
    if (b.kind === "army_camp") out.push(`الجيش: <b>${C.fmt(a.used)}</b> / ${C.fmt(a.capacity)} (كل المعسكرات)`);
    if (b.kind === "laboratory") {
      out.push(a.research ? `⏳ يطوّر ${C.esc(troop(a.research.kind).name)} ← مستوى ${a.research.level} • ${C.fmtTime(a.research.end - C.now())}` : "المختبر فاضي — طوّر جندي");
    }
    return out;
  }
  function panelAction(b) {
    if (b.level < 1) return "";
    if (b.kind === "barracks") return `<button class="act up" data-act="army_train"><i>⚔️</i>تدريب</button>`;
    if (b.kind === "army_camp") return `<button class="act up" data-act="army_view"><i>🏕️</i>الجيش</button>`;
    if (b.kind === "laboratory") return `<button class="act up" data-act="army_lab"><i>⚗️</i>أبحاث</button>`;
    return "";
  }

  // ─────────── المؤقت والحالة ───────────
  function tick() {
    const a = army(); if (!a) return;
    if (!isOpen() || A.edit) return;
    const t = C.now();
    document.querySelectorAll("#sheet-body .q-time").forEach((el) => { el.textContent = C.fmtTime(Number(el.dataset.end) - t); });
    const head = a.queue[0], bar = document.querySelector("#sheet-body .q-item.head .q-bar span");
    if (head && bar) bar.style.width = Math.max(0, Math.min(1, (t - a.since) / head.each)) * 100 + "%";
    const g = document.querySelector("#sheet-body .q-gems"); if (g) g.textContent = "💎 " + C.speedupGems(queueLeft());
    const r = a.research;
    if (r) {
      const rt = document.querySelector("#sheet-body .r-time"); if (rt) rt.textContent = C.fmtTime(r.end - t);
      const rb = document.querySelector("#sheet-body .r-bar"); if (rb) rb.style.width = Math.max(0, Math.min(1, (t - r.start) / Math.max(1, r.end - r.start))) * 100 + "%";
      const rg = document.querySelector("#sheet-body .r-gems"); if (rg) rg.textContent = "💎 " + C.speedupGems(r.end - t);
    }
  }
  function nextDue() {                              // أقرب وقت يتغير فيه شي بالجيش (عشان نحدّث من السيرفر)
    const a = army(); if (!a) return null;
    const list = [];
    if (a.queue.length) list.push(a.since + a.queue[0].each);
    if (a.research) list.push(a.research.end);
    return list.length ? Math.min(...list) : null;
  }
  function onState() { if (isOpen()) render(); }
  function celebrate(d) {
    const v = C.village();
    if (d.job === "trained") {
      const what = Object.entries(d.troops).map(([k, n]) => `${n} ${troop(k) ? troop(k).name : k}`).join(" و ");
      const camp = C.S.k && C.S.k.buildings.find((b) => b.kind === "army_camp");
      if (camp && v) { v.effect(camp.id, "collect"); v.floatText(camp.id, "⚔️ +" + Object.values(d.troops).reduce((s, n) => s + n, 0), "#ffe066"); }
      C.toast(`⚔️ جاهز: ${what}`, "good");
      return true;
    }
    if (d.job === "research") {
      const lab = C.S.k && C.S.k.buildings.find((b) => b.kind === "laboratory");
      if (lab && v) { v.effect(lab.id, "done"); v.floatText(lab.id, `⬆️ ${troop(d.troop).name} ${d.level}`, "#e3a8ff", true); }
      C.toast(`⚗️ ${troop(d.troop).name} صار مستوى ${d.level}`, "good");
      return true;
    }
    return false;
  }
  function villageArmy() {                          // الجنود اللي يتمشون حول المعسكر (للرسم بس)
    const a = army(); if (!a) return [];
    const left = (cat().troops || []).map((t) => [t.key, mine(t.key).count]), out = [];
    for (let more = true; more;) {                  // بالتناوب ← كل الأنواع تبان حتى لو العدد محدود بالرسم
      more = false;
      for (const e of left) if (e[1] > 0) { out.push(e[0]); e[1]--; more = true; }
    }
    return out;
  }

  function init(core) {
    C = core;
    $("sheet-body").addEventListener("click", (e) => {
      if (!isOpen()) return;
      const tab = e.target.closest("[data-atab]");
      if (tab) { A.tab = tab.dataset.atab; C.haptic("light"); render(); return; }
      const btn = e.target.closest("[data-aact]");
      if (btn) { if (!btn.disabled) act(btn.dataset.aact, btn); return; }
      const card = e.target.closest(".tcard[data-troop]");
      if (card) train(card.dataset.troop, 1);
    });
  }
  window.ZKArmy = { init, open, isOpen, render, tick, nextDue, onState, celebrate, panelLines, panelAction, villageArmy };
})();
