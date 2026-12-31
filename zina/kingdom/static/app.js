/* مملكة زينا — واجهة اللعبة. السيرفر هو الحكم: هنا عرض وحركة وطلبات بس (كل رقم يجي من السيرفر). */
(function () {
  "use strict";
  const tg = window.Telegram && window.Telegram.WebApp;
  const $ = (id) => document.getElementById(id);
  const S = { cat: null, k: null, offset: 0, sel: null, mode: "view", kinds: {}, obst: {}, tab: "resources", refreshing: false, inflight: 0 };
  let village = null;

  // ─────────── أدوات ───────────
  const fmt = (n) => Math.floor(Number(n) || 0).toLocaleString("en-US");
  const now = () => Date.now() / 1000 + S.offset;
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function fmtTime(sec) {
    sec = Math.max(0, Math.ceil(sec));
    if (sec === 0) return "فوري";
    const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    if (d) return `${d}ي${h ? " " + h + "س" : ""}`;
    if (h) return `${h}س${m ? " " + m + "د" : ""}`;
    if (m) return `${m}د${s ? " " + s + "ث" : ""}`;
    return `${s}ث`;
  }
  function ago(at) {
    const s = Math.max(0, now() - at);
    if (s < 60) return "الحين";
    if (s < 3600) return `قبل ${Math.floor(s / 60)}د`;
    if (s < 86400) return `قبل ${Math.floor(s / 3600)}س`;
    return `قبل ${Math.floor(s / 86400)}ي`;
  }
  const RES_NAME = { gold: "ذهب", elixir: "إكسير", gems: "جوهرة" };
  const ico = (res) => `<i class="ico mini ${res}"></i>`;
  function costHTML(res, amount) {
    const bad = S.k && S.k.res[res] < amount;
    return `<span class="${bad ? "cost-bad" : ""}">${ico(res)} ${fmt(amount)}</span>`;
  }
  function rid() {
    const a = new Uint8Array(12);
    (window.crypto || {}).getRandomValues ? window.crypto.getRandomValues(a) : a.forEach((_, i) => (a[i] = Math.random() * 256));
    return "r" + [...a].map((x) => x.toString(36).padStart(2, "0")).join("").slice(0, 20);
  }
  function haptic(kind) {
    try {
      const h = tg && tg.HapticFeedback;
      if (!h) return;
      if (kind === "ok" || kind === "bad") h.notificationOccurred(kind === "ok" ? "success" : "error");
      else h.impactOccurred(kind || "light");
    } catch (_) { /* قديم */ }
  }
  function speedupGems(sec) {
    const pts = (S.cat && S.cat.speedup) || [[0, 0], [60, 1]];
    if (sec <= 0) return 0;
    for (let i = 1; i < pts.length; i++) {
      const [s0, g0] = pts[i - 1], [s1, g1] = pts[i];
      if (sec <= s1) return Math.max(1, Math.ceil(g0 + (g1 - g0) * (sec - s0) / (s1 - s0)));
    }
    const [s0, g0] = pts[pts.length - 2], [s1, g1] = pts[pts.length - 1];
    return Math.ceil(g1 + (g1 - g0) * (sec - s1) / (s1 - s0));
  }

  const REASONS = {
    auth: "افتح اللعبة من زر البوت 🔐", auth_expired: "انتهت الجلسة — سكّر اللعبة وافتحها من البوت مرة ثانية", rate: "شوي شوي 😅 جرّب بعد ثواني",
    banned: "حسابك موقوف من المملكة", server: "صار خلل بالسيرفر — جرّب مرة ثانية", network: "النت مقطوع — جرّب مرة ثانية 📶", bad_request: "طلب غير صحيح",
    not_found: "ما لقيت هذا الشي", too_big: "طلب كبير", name_short: "الاسم قصير (٣ حروف على الأقل)", name_long: "الاسم طويل (٢٤ حرف بالكثير)",
    name_chars: "استخدم حروف وأرقام ومسافات بس", name_letters: "لازم الاسم فيه حرفين على الأقل", name_reserved: "هذا الاسم محجوز", name_taken: "الاسم مأخوذ — اختار غيره",
    no_kingdom: "ما عندك مملكة", has_kingdom: "عندك مملكة من قبل", unknown_kind: "مبنى غير معروف", blocked: "المكان مو فاضي أو برا حدود القرية",
    no_builder: "كل العمّال مشغولين 👷 — انتظر أو سرّع بالجواهر", max_level: "وصل لأعلى مستوى متاح", busy: "هذا المبنى مشغول الحين", not_busy: "ما فيه شغل عليه",
    nothing: "ما فيه شي تجمعه الحين", not_movable: "هذا ما ينقل",
    locked: (e) => `يفتح بقلعة مستوى ${e.castle}`,
    max_count: (e) => (e.castle ? `وصلت الحد — تقدر تبني زيادة بقلعة مستوى ${e.castle}` : "وصلت الحد الأقصى من هذا المبنى"),
    not_enough: (e) => `ينقصك ${fmt(e.need)} ${RES_NAME[e.res] || ""}`,
    castle_required: (e) => `يحتاج قلعة مستوى ${e.castle}`,
    storage_full: (e) => `المخزن ممتلئ — ابنِ أو طوّر ${e.res === "gold" ? "خزينة الذهب" : "خزان الإكسير"}`,
    price_changed: (e) => `السعر صار ${e.gems} جوهرة — جرّب مرة ثانية`,
    // الجيش (المرحلة 2)
    no_barracks: "ابنِ الثكنة أول (أو انتظر لين يخلص بناها)", no_lab: "ابنِ المختبر أول (يفتح بقلعة مستوى ٣)",
    troop_locked: (e) => `هذا الجندي يفتح بثكنة مستوى ${e.barracks}`,
    housing: (e) => `المعسكرات ما تكفي — المكان الفاضي ${fmt(e.free)} وتحتاج ${fmt(e.need)} ⛺`,
    queue_full: "طابور التدريب ممتلئ — انتظر شوي أو سرّعه", unknown_troop: "جندي غير معروف",
    lab_busy: "المختبر يتطور الحين — انتظر لين يخلص", lab_researching: "المختبر مشغول ببحث — خلّصه أو ألغه أول",
    lab_required: (e) => `يحتاج مختبر مستوى ${e.lab}`, research_busy: "فيه بحث شغال — بحث واحد بنفس الوقت",
    army_ready: "جيش التشكيلة جاهز أو بالطابور ✔️",
    // الهجوم والدفاع (المرحلة 3)
    no_army: "ما عندك جيش جاهز — درّب جنود أول ⚔️", no_scout: "ما فيه خصم — دوّر من جديد 🔎",
    scout_expired: "انتهى وقت الاستكشاف — دوّر من جديد 🔎", target_gone: "الخصم ما عاد موجود — دوّر غيره",
    bad_deploy: "ترتيب الإنزال غير صحيح", deploy_zone: "ما تقدر تنزل جنود لاصق بالمباني — برا المنطقة الحمراء",
    not_enough_troops: (e) => `ما عندك جنود كفاية من ${troopName(e.kind)} (عندك ${fmt(e.have)})`,
    shield_active: "عندك حماية — وافق إنها تنتهي قبل ما تهاجم لاعب 🛡️", replay_gone: "الإعادة قديمة وما عادت محفوظة",
    // ورشة الحصار + VIP
    no_workshop: "ابنِ ورشة الحصار أول (تفتح بقلعة مستوى ٢) 🛠️", unknown_siege: "آلة غير معروفة",
    siege_locked: (e) => `هذي الآلة تفتح بورشة مستوى ${e.workshop}`,
    siege_full: (e) => `الورشة مليانة — تخزن ${fmt(e.holds)} آلات بالكثير (طوّرها عشان تخزن أكثر)`,
    siege_limit: (e) => `تقدر تنزل ${e.limit} آلة حصار بكل هجوم${e.vip ? "" : " — VIP ينزل آلتين 👑"}`,
    vip_only: "هذي الميزة لـ VIP بس 👑", pay_down: "الدفع مو متاح الحين — جرّب بعد شوي أو اكتب /vip بخاص البوت",
  };
  function troopName(kind) {
    const t = ((S.cat && S.cat.troops) || []).concat((S.cat && S.cat.siege) || []).find((x) => x.key === kind);
    return t ? t.name : (kind || "");
  }
  function reasonText(err) {
    const v = REASONS[err && err.reason] || REASONS.server;
    return typeof v === "function" ? v(err) : v;
  }

  // ─────────── السيرفر ───────────
  async function api(action, body, write) {
    body = body || {};
    let lastErr = null;
    for (let attempt = 0; attempt < (write ? 3 : 2); attempt++) {
      let res;
      try {
        res = await fetch("api/" + action, {
          method: "POST", headers: { "Content-Type": "application/json", "X-Init-Data": (tg && tg.initData) || "" },
          body: JSON.stringify(body),
        });
      } catch (e) {                                 // انقطاع ← نعيد بنفس rid (السيرفر ما ينفذها مرتين)
        lastErr = { reason: "network" };
        await new Promise((r) => setTimeout(r, 500 + attempt * 700));
        continue;
      }
      let data;
      try { data = await res.json(); } catch (_) { data = { ok: false, reason: "server" }; }
      if (!data.ok) throw data;
      return data;
    }
    throw lastErr || { reason: "network" };
  }

  // ─────────── الإشعارات ───────────
  let toastTimer = 0;
  function toast(text, kind) {
    const t = $("toast");
    t.textContent = text; t.className = "toast" + (kind ? " " + kind : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add("hidden"), 2800);
  }
  function fail(err) { toast("❌ " + reasonText(err), "bad"); haptic("bad"); }

  // ─────────── التلميحات للاعب الجديد ───────────
  const TIPS = [
    ["collect", "👆 اضغط على الكيس فوق منجم الذهب عشان تجمع الذهب"],
    ["shop", "🛠️ اضغط «بناء» وابنِ مبنى جديد — جرّب خزينة الذهب"],
    ["upgrade", "⬆️ اضغط على أي مبنى ثم «تطوير» عشان تكبّره"],
  ];
  function tipsDone() { try { return JSON.parse(localStorage.getItem("zk2_tips") || "[]"); } catch (_) { return []; } }
  function doneTip(key) {
    const d = tipsDone();
    if (!d.includes(key)) { d.push(key); try { localStorage.setItem("zk2_tips", JSON.stringify(d)); } catch (_) { /* خاص */ } }
    showTip();
  }
  function showTip() {
    const d = tipsDone(), next = TIPS.find(([k]) => !d.includes(k));
    if (!next || S.mode !== "view") { $("tip").classList.add("hidden"); return; }
    $("tip-text").textContent = next[1]; $("tip").dataset.key = next[0]; $("tip").classList.remove("hidden");
  }

  // ─────────── الكتالوج ───────────
  const spec = (kind) => S.kinds[kind] || S.obst[kind];
  const sizeOf = (kind) => (spec(kind) || { size: 1 }).size;
  const lvl = (kind, level) => (S.kinds[kind] ? S.kinds[kind].levels[level - 1] : null);
  const maxCount = (kind, castle) => { const c = S.kinds[kind].counts; return c[Math.max(0, Math.min(castle, c.length) - 1)]; };
  const countOf = (kind) => S.k.buildings.filter((b) => b.kind === kind).length;
  const art = (kind, level) => {
    if (kind === "castle") return `img/${level >= 7 ? "castle3" : level >= 4 ? "castle2" : "castle1"}.webp`;
    return (S.cat.images || []).includes(kind) ? `img/${kind}.webp` : null;
  };
  function artHTML(kind, level, cls) {
    const src = art(kind, level || 1);
    return src ? `<div class="${cls}" style="background-image:url('s/${src}')"></div>` : `<div class="${cls}">${spec(kind).emoji}</div>`;
  }
  function hutPrice() { const n = countOf("builder_hut"); return S.cat.huts.gems[n - S.cat.huts.start]; }
  function buildCost(kind) {
    if (kind === "builder_hut") return { res: "gems", amount: hutPrice() || 0, time: 0 };
    const l = lvl(kind, 1);
    return { res: S.kinds[kind].res, amount: l.cost, time: l.time };
  }

  // ─────────── الحالة ───────────
  function apply(res) {
    if (!res || !res.kingdom) return;
    S.offset = res.now - Date.now() / 1000;
    S.stateAt = res.now;
    const prev = S.k;
    for (const d of res.done || []) celebrate(d, prev);
    S.k = res.kingdom;
    village.setData(S.k.buildings, res.now);
    if (window.ZKArmy) { village.setArmy(window.ZKArmy.villageArmy(), S.k.army); window.ZKArmy.onState(); }
    if (window.ZKBattle) window.ZKBattle.onState();
    village.setSiege(S.k.siege);
    if (window.ZKSiege) window.ZKSiege.onState();
    if (window.ZKVip) window.ZKVip.onState();
    hud(prev);
    if (S.sel != null) {
      const b = S.k.buildings.find((x) => x.id === S.sel);
      if (b) panel(b); else deselect();
    }
  }
  function celebrate(d, prev) {
    if (window.ZKArmy && window.ZKArmy.celebrate(d)) { haptic("ok"); return; }
    if (window.ZKSiege && window.ZKSiege.celebrate(d)) { haptic("ok"); return; }
    const name = spec(d.kind) ? spec(d.kind).name : "";
    if (d.job === "clear") {
      village.effect(d.id, "done"); village.floatText(d.id, `+${d.gems} 💎`, "#7ff5dc", true);
      toast(`🧹 انشالت ${name} — حصلت ${d.gems} جوهرة 💎`, "good");
    } else {
      village.effect(d.id, "done");
      village.floatText(d.id, d.job === "build" ? "✨ اكتمل!" : `⬆️ مستوى ${d.level}`, "#ffe066", true);
      toast(d.job === "build" ? `✨ اكتمل بناء ${name}` : `✨ ${name} صار مستوى ${d.level}`, "good");
    }
    haptic("ok");
  }
  function hud(prev) {
    const k = S.k;
    $("k-name").textContent = k.name;
    $("k-castle").textContent = k.castle;
    const bl = k.builders;
    $("k-builders").textContent = `👷 ${bl.free}/${bl.total} فاضي`;
    $("k-builders").classList.toggle("full", bl.free === 0);
    for (const res of ["gold", "elixir", "gems"]) {
      const el = document.querySelector(`.res[data-res="${res}"]`);
      const v = k.res[res];
      el.querySelector(".val").textContent = fmt(v) + (k.cap[res] ? "" : "");
      if (k.cap[res]) {
        el.querySelector(".fill").style.width = Math.min(100, v / k.cap[res] * 100) + "%";
        el.classList.toggle("full", v >= k.cap[res]);
        el.title = `${fmt(v)} / ${fmt(k.cap[res])}`;
      }
      if (prev && prev.res[res] !== v) { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); }
    }
  }
  async function refresh() {
    if (S.refreshing) return;
    S.refreshing = true;
    try { apply(await api("me")); } catch (e) { /* المحاولة الجاية */ } finally { S.refreshing = false; }
  }

  // ─────────── المبنى المختار ───────────
  function deselect() {
    S.sel = null; village.select(null); $("panel").classList.add("hidden");
  }
  function select(b) {
    if (S.mode !== "view") return;
    S.sel = b.id; village.select(b.id); haptic("light");
    panel(b);
  }
  function storedNow(b) {
    if (b.cap == null) return 0;
    return Math.min(b.cap, b.stored + (b.rate || 0) * Math.max(0, now() - (S.stateAt || now())) / 3600);
  }
  function infoLines(b) {
    const s = spec(b.kind), l = lvl(b.kind, Math.max(1, b.level)) || {};
    const out = [];
    if (S.obst[b.kind]) {
      out.push(`إزالتها: ${costHTML(s.res, s.cost)} • ${fmtTime(s.time)} • تعطيك ${ico("gems")} ${s.gems}`);
      return out.join("<br>");
    }
    if (s.produces && b.level >= 1) out.push(`الإنتاج: <b>${fmt(l.rate)}</b> ${ico(s.produces)}/ساعة • السعة ${fmt(l.capacity)}` + (b.job ? " • (واقف وقت التطوير)" : ""));
    if (s.stores && b.level >= 1) out.push(`السعة: <b>${fmt(l.storage)}</b> ${ico(s.stores)}`);
    if (b.kind === "castle") out.push(`تخزّن ${fmt(l.storage)} ${ico("gold")} و ${fmt(l.storage)} ${ico("elixir")} • مستواها يفتح مباني جديدة`);
    if (b.kind === "builder_hut") out.push(`فيه عامل واحد • العمّال الفاضيين: ${S.k.builders.free}/${S.k.builders.total}`);
    if (l.dps) out.push(`الضرر ${l.dps}/ثانية • المدى ${l.range} • الصلابة ${fmt(l.hp)}`);
    if (l.housing) out.push(`يسع ${l.housing} من الجنود`);
    if (b.kind === "wall") out.push(`الصلابة ${fmt(l.hp)}`);
    if (window.ZKArmy && S.k.army) out.push(...window.ZKArmy.panelLines(b));
    if (window.ZKSiege && S.k.siege) out.push(...window.ZKSiege.panelLines(b));
    if (s.soon) out.push(`<span class="soon">⏳ ${esc(s.soon)}</span>`);
    return out.join("<br>") || esc(s.desc);
  }
  function panel(b) {
    const s = spec(b.kind);
    $("p-name").textContent = s.name;
    $("p-level").textContent = S.obst[b.kind] ? "عائق" : b.level ? `مستوى ${b.level}` : "قيد البناء";
    $("p-info").innerHTML = infoLines(b);
    const acts = [];
    if (b.job) {
      const gems = speedupGems(b.end - now());
      acts.push(`<button class="act gem" data-act="speedup"><i>⚡</i>إنهاء الحين<small>💎 ${gems}</small></button>`);
      acts.push(`<button class="act stop" data-act="cancel"><i>✖️</i>إلغاء</button>`);
    } else if (S.obst[b.kind]) {
      acts.push(`<button class="act up" data-act="clear"><i>🧹</i>إزالة<small>${costHTML(s.res, s.cost)}</small></button>`);
    } else {
      if (b.cap != null && storedNow(b) >= 1) acts.push(`<button class="act" data-act="collect"><i>${s.produces === "gold" ? "🪙" : "🧪"}</i>جمع<small>${fmt(storedNow(b))}</small></button>`);
      if (window.ZKArmy && S.k.army) { const a = window.ZKArmy.panelAction(b); if (a) acts.push(a); }
      if (window.ZKSiege && S.k.siege) { const a = window.ZKSiege.panelAction(b); if (a) acts.push(a); }
      const nxt = lvl(b.kind, b.level + 1);
      if (nxt) acts.push(`<button class="act up" data-act="upgrade"><i>⬆️</i>تطوير<small>${costHTML(s.res, nxt.cost)}</small></button>`);
    }
    if (!S.obst[b.kind]) {
      acts.push(`<button class="act" data-act="info"><i>ℹ️</i>معلومات</button>`);
      acts.push(`<button class="act" data-act="move"><i>↔️</i>نقل</button>`);
      if (b.kind !== "wall") acts.push(`<button class="act" data-act="rotate"><i>🔄</i>تدوير</button>`);
    }
    $("p-actions").innerHTML = acts.join("");
    statusLine(b);
    $("panel").classList.remove("hidden");
  }
  function statusLine(b) {
    const el = $("p-status");
    if (!b.job) { el.textContent = ""; return; }
    const verb = b.job === "clear" ? "🧹 يتشال" : b.job === "build" ? "🔨 يتبنى" : "🔨 يتطور";
    el.textContent = `${verb} • ${fmtTime(b.end - now())}`;
  }
  $("p-actions").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-act]");
    if (!btn || S.sel == null) return;
    const b = S.k.buildings.find((x) => x.id === S.sel);
    if (!b) return;
    haptic("light");
    ({ upgrade: upgradeSheet, info: infoSheet, move: startMove, rotate, speedup: speedupSheet, cancel: cancelSheet, clear: doClear, collect: doCollect,
      army_train: () => window.ZKArmy.open("train"), army_view: () => window.ZKArmy.open("train"), army_lab: () => window.ZKArmy.open("lab"),
      siege_open: () => window.ZKSiege.open() })[btn.dataset.act](b);
  });

  // ─────────── النافذة ───────────
  function sheet(html) { $("sheet-body").innerHTML = html; $("sheet").classList.remove("hidden"); }
  function closeSheet() { $("sheet").classList.add("hidden"); $("sheet-body").innerHTML = ""; }
  $("sheet-close").addEventListener("click", closeSheet);
  $("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) closeSheet(); });

  function statRows(kind, cur, nxt) {
    const rows = [];
    const add = (label, key, unit) => {
      if (!(nxt || cur) || ((nxt || cur)[key] == null)) return;
      const a = cur ? cur[key] : null, z = nxt ? nxt[key] : null;
      rows.push(`<li><span>${label}</span><b>${a != null ? fmt(a) : ""}${z != null && a != null && z !== a ? ` <span class="up">← ${fmt(z)}</span>` : z != null && a == null ? fmt(z) : ""}${unit || ""}</b></li>`);
    };
    add("الإنتاج بالساعة", "rate"); add("سعة التجميع", "capacity"); add("سعة التخزين", "storage"); add("الضرر بالثانية", "dps");
    add("المدى", "range"); add("سعة الجنود", "housing"); add("أنواع الجنود", "unlocks"); add("الصلابة", "hp");
    return rows.join("");
  }
  function whyUpgrade(b, nxt) {
    if (b.job) return "المبنى مشغول الحين";
    if (!nxt) return "وصل لأعلى مستوى متاح";
    if (nxt.castle > S.k.castle) return `يحتاج قلعة مستوى ${nxt.castle}`;
    if (nxt.time > 0 && S.k.builders.free < 1) return "كل العمّال مشغولين 👷 — انتظر أو سرّع بالجواهر";
    if (b.kind === "wall" && S.k.builders.free < 1) return "كل العمّال مشغولين 👷";
    const res = S.kinds[b.kind].res;
    if (S.k.res[res] < nxt.cost) return `ينقصك ${fmt(nxt.cost - S.k.res[res])} ${RES_NAME[res]}`;
    return "";
  }
  function upgradeSheet(b) {
    const s = spec(b.kind), cur = lvl(b.kind, b.level), nxt = lvl(b.kind, b.level + 1);
    const why = whyUpgrade(b, nxt);
    sheet(`${artHTML(b.kind, b.level + 1, "info-art")}
      <h2>تطوير ${esc(s.name)}</h2>
      <p class="sub">من مستوى ${b.level} إلى مستوى ${b.level + 1}</p>
      <ul class="stats">${statRows(b.kind, cur, nxt)}
        <li><span>التكلفة</span><b>${costHTML(s.res, nxt.cost)}</b></li>
        <li><span>الوقت</span><b>${fmtTime(nxt.time)}</b></li></ul>
      ${s.produces ? `<p class="note">وقت التطوير المنجم يوقف إنتاجه — اللي فيه يبقى محفوظ لك.</p>` : ""}
      ${why ? `<p class="why" id="u-why">${esc(why)}</p>` : ""}
      <div class="row-btns"><button class="btn green" id="u-go" ${why ? "disabled" : ""}>⬆️ تطوير — ${fmt(nxt.cost)} ${RES_NAME[s.res]}</button></div>`);
    $("u-go").addEventListener("click", async () => {
      $("u-go").disabled = true;
      try {
        const res = await api("upgrade", { rid: rid(), id: b.id }, true);
        closeSheet(); apply(res);
        village.effect(b.id, "upgrade");
        toast(nxt.time ? `🔨 بدأ تطوير ${s.name} • ${fmtTime(nxt.time)}` : `✨ ${s.name} صار مستوى ${b.level + 1}`, "good");
        haptic("medium"); doneTip("upgrade");
      } catch (e) { fail(e); if ($("u-go")) $("u-go").disabled = false; }
    });
  }
  function infoSheet(b) {
    const s = spec(b.kind), cur = lvl(b.kind, Math.max(1, b.level)), nxt = lvl(b.kind, b.level + 1);
    const levels = S.kinds[b.kind].levels.length;
    sheet(`${artHTML(b.kind, b.level, "info-art")}
      <h2>${esc(s.name)}</h2>
      <p class="sub">${esc(s.desc)}</p>
      <ul class="stats">${statRows(b.kind, cur, null)}
        <li><span>المستوى</span><b>${b.level} / ${levels}</b></li>
        ${nxt ? `<li><span>المستوى الجاي يحتاج</span><b>قلعة ${nxt.castle}</b></li>` : ""}</ul>
      ${s.soon ? `<p class="note">⏳ ${esc(s.soon)}</p>` : ""}`);
  }
  function speedupSheet(b) {
    const left = b.end - now(), gems = speedupGems(left), s = spec(b.kind);
    const enough = S.k.res.gems >= gems;
    sheet(`<h2>⚡ إنهاء فوري</h2>
      <p class="sub">${esc(s.name)} — باقي ${fmtTime(left)}</p>
      <ul class="stats"><li><span>السعر</span><b>${costHTML("gems", gems)}</b></li><li><span>جواهرك</span><b>${fmt(S.k.res.gems)}</b></li></ul>
      ${enough ? "" : `<p class="why">جواهرك ما تكفي</p>`}
      <div class="row-btns"><button class="btn ghost" id="s-back">رجوع</button><button class="btn purple" id="s-go" ${enough ? "" : "disabled"}>⚡ أنهِ الحين 💎 ${gems}</button></div>`);
    $("s-back").addEventListener("click", closeSheet);
    $("s-go").addEventListener("click", async () => {
      $("s-go").disabled = true;
      try {
        const res = await api("speedup", { rid: rid(), id: b.id, max_gems: gems }, true);
        closeSheet(); apply(res);
      } catch (e) { fail(e); closeSheet(); }
    });
  }
  function cancelSheet(b) {
    const s = spec(b.kind), paid = b.job === "clear" ? { res: s.res, amount: s.cost } : (() => {
      const l = lvl(b.kind, b.level + 1) || lvl(b.kind, 1); return { res: s.res, amount: l.cost };
    })();
    const back = Math.floor(paid.amount * (S.cat.refund || 0.5));
    const what = b.job === "clear" ? "الإزالة" : b.job === "build" ? "البناء" : "التطوير";
    sheet(`<h2>✖️ إلغاء ${what}</h2>
      <p class="sub">${esc(s.name)} — يرجع لك نص اللي دفعته (لين حد المخزن)</p>
      <ul class="stats refund"><li><span>يرجع لك</span><b>${ico(paid.res)} ${fmt(back)}</b></li></ul>
      <div class="row-btns"><button class="btn ghost" id="x-back">رجوع</button><button class="btn red" id="x-go">إلغاء ${what}</button></div>`);
    $("x-back").addEventListener("click", closeSheet);
    $("x-go").addEventListener("click", async () => {
      $("x-go").disabled = true;
      try {
        village.effect(b.id, "cancel");
        const res = await api("cancel", { rid: rid(), id: b.id }, true);
        closeSheet(); apply(res);
        const got = Object.entries(res.refund || {}).map(([r, v]) => `${fmt(v)} ${RES_NAME[r]}`).join(" و ");
        toast(`انلغى ${what}${got ? " — رجع لك " + got : ""}`);
      } catch (e) { fail(e); closeSheet(); }
    });
  }

  // ─────────── الجمع ───────────
  async function doCollect(b) {
    if (S.collecting) return;
    S.collecting = true;
    const from = village.bubbleScreen(b.id) || village.screenOf(b.id);
    try {
      const res = await api("collect", { rid: rid(), id: b.id }, true);
      for (const [id, amount] of Object.entries(res.from || {})) {
        village.effect(Number(id), "collect");
        village.floatText(Number(id), `+${fmt(amount)}`, res.res === "gold" ? "#ffe066" : "#e3a8ff");
      }
      flyCoins(from, res.res, Math.min(10, 3 + Math.floor(res.amount / 150)));
      setTimeout(() => apply(res), 650);                 // الرقم يتحدث لما توصل العملات
      haptic("light");
      if (res.full) toast(`المخزن امتلأ 📦 — ${res.res === "gold" ? "ابنِ/طوّر خزينة الذهب" : "ابنِ/طوّر خزان الإكسير"}`);
      doneTip("collect");
    } catch (e) { fail(e); } finally { setTimeout(() => (S.collecting = false), 300); }
  }
  function flyCoins(from, res, n) {
    if (!from) return;
    const target = document.querySelector(`.res[data-res="${res}"] .ico`);
    const r = target.getBoundingClientRect(), c = $("village").getBoundingClientRect();
    for (let i = 0; i < n; i++) {
      const el = document.createElement("div");
      el.className = "coin";
      el.innerHTML = `<i class="ico ${res}"></i>`;
      const sx = c.left + from.x + (Math.random() - 0.5) * 30, sy = c.top + from.y + (Math.random() - 0.5) * 20;
      el.style.left = sx + "px"; el.style.top = sy + "px";
      $("fly").appendChild(el);
      setTimeout(() => {
        el.style.transform = `translate(${r.left + r.width / 2 - sx - 11}px, ${r.top + r.height / 2 - sy - 11}px) scale(.8)`;
        el.style.opacity = "0.2";
      }, 30 + i * 45);
      setTimeout(() => el.remove(), 900 + i * 45);
    }
  }

  // ─────────── العوائق ───────────
  async function doClear(b) {
    try {
      const res = await api("clear", { rid: rid(), id: b.id }, true);
      apply(res); village.effect(b.id, "build");
      toast(`🧹 العامل بدأ يشيل ${spec(b.kind).name}`);
    } catch (e) { fail(e); }
  }

  // ─────────── البناء والنقل ───────────
  function fits(g) {
    const s = sizeOf(g.kind), G = S.cat.grid;
    if (g.x < 0 || g.y < 0 || g.x > G - s || g.y > G - s) return false;
    return !S.k.buildings.some((b) => {
      if (b.id === g.id) return false;
      const bs = sizeOf(b.kind);
      return g.x < b.x + bs && b.x < g.x + s && g.y < b.y + bs && b.y < g.y + s;
    });
  }
  function freeSpot(kind, near) {
    const s = sizeOf(kind), G = S.cat.grid;
    const castle = S.k.buildings.find((b) => b.kind === "castle") || { x: G / 2, y: G / 2 };
    const cx = near ? near.x : castle.x + 2, cy = near ? near.y : castle.y + 2;
    for (let r = 0; r < G; r++) {
      for (let dx = -r; dx <= r; dx++) {
        for (let dy = -r; dy <= r; dy++) {
          if (Math.max(Math.abs(dx), Math.abs(dy)) !== r) continue;
          const g = { kind, x: Math.round(cx + dx - (near ? 0 : s / 2)), y: Math.round(cy + dy - (near ? 0 : s / 2)), id: -1 };
          if (fits(g)) return g;
        }
      }
    }
    return null;
  }
  function placebar(title, sub) {
    $("pb-title").innerHTML = title; $("pb-sub").textContent = sub || "اسحب المبنى أو اضغط مكان فاضي";
    $("pb-sub").classList.remove("bad");
    $("placebar").classList.remove("hidden"); $("dock").classList.add("hidden"); $("panel").classList.add("hidden"); $("tip").classList.add("hidden");
  }
  function endPlacement() {
    S.mode = "view"; S.placing = null; village.ghost(null); village.hide(null);
    $("placebar").classList.add("hidden"); $("dock").classList.remove("hidden");
    showTip();
  }
  function startPlace(kind, near) {
    const g = freeSpot(kind, near);
    if (!g) { toast("ما فيه مكان فاضي — شيل عوائق أو انقل مباني", "bad"); return; }
    closeSheet(); deselect();
    S.mode = "place"; S.placing = { kind };
    village.ghost({ id: -1, kind, x: g.x, y: g.y, rot: 0, level: 1 });
    village.centerOn(g.x, g.y, sizeOf(kind));
    const c = buildCost(kind);
    placebar(`${esc(spec(kind).name)} — ${costHTML(c.res, c.amount)}${c.time ? " • " + fmtTime(c.time) : ""}`);
  }
  function startMove(b) {
    S.mode = "move"; S.placing = { id: b.id, kind: b.kind };
    $("panel").classList.add("hidden");
    village.hide(b.id);
    village.ghost({ id: b.id, kind: b.kind, x: b.x, y: b.y, rot: b.rot, level: b.level, job: b.job });
    placebar(`نقل ${esc(spec(b.kind).name)}`);
  }
  async function rotate(b) {
    try {
      const res = await api("move", { rid: rid(), id: b.id, x: b.x, y: b.y, rot: b.rot ? 0 : 1 }, true);
      apply(res); village.effect(b.id, "move");
    } catch (e) { fail(e); }
  }
  $("pb-rot").addEventListener("click", () => {
    const g = village.getGhost(); if (!g) return;
    g.rot = g.rot ? 0 : 1; haptic("light");
  });
  $("pb-cancel").addEventListener("click", () => {
    const id = S.placing && S.placing.id;
    endPlacement();
    if (id) { S.sel = id; village.select(id); const b = S.k.buildings.find((x) => x.id === id); if (b) panel(b); }
  });
  $("pb-ok").addEventListener("click", async () => {
    const g = village.getGhost();
    if (!g || S.busyPlace) return;
    if (!fits(g)) { $("pb-sub").textContent = "❌ المكان مو فاضي — اسحبه لمكان أخضر"; $("pb-sub").classList.add("bad"); haptic("bad"); return; }
    S.busyPlace = true;
    try {
      if (S.mode === "move") {
        const res = await api("move", { rid: rid(), id: g.id, x: g.x, y: g.y, rot: g.rot }, true);
        const id = g.id;
        endPlacement(); apply(res); village.effect(id, "move");
        S.sel = id; village.select(id); const b = S.k.buildings.find((x) => x.id === id); if (b) panel(b);
      } else {
        const kind = g.kind;
        const res = await api("build", { rid: rid(), kind, x: g.x, y: g.y, rot: g.rot }, true);
        apply(res);
        village.effect(res.id, "build");
        haptic("medium"); doneTip("shop");
        const c = buildCost(kind);
        if (kind === "wall" && countOf("wall") < maxCount("wall", S.k.castle) && S.k.res.gold >= lvl("wall", 1).cost && S.k.builders.free > 0) {
          const next = [[1, 0], [0, 1], [-1, 0], [0, -1]].map(([dx, dy]) => ({ id: -1, kind, x: g.x + dx, y: g.y + dy })).find(fits) || freeSpot(kind, g);
          if (next) { village.ghost({ id: -1, kind, x: next.x, y: next.y, rot: 0, level: 1 }); toast("🧱 انبنى — كمّل الأسوار أو اضغط ✕"); return; }
        }
        endPlacement();
        toast(c.time ? `🔨 بدأ بناء ${spec(kind).name} • ${fmtTime(c.time)}` : `✨ انبنى ${spec(kind).name}`, "good");
        S.sel = res.id; village.select(res.id); const b = S.k.buildings.find((x) => x.id === res.id); if (b) panel(b);
      }
    } catch (e) { fail(e); } finally { S.busyPlace = false; }
  });

  // ─────────── المتجر ───────────
  function shopSheet() {
    deselect();
    const tabs = S.cat.categories.map((c) => `<button class="tab ${S.tab === c.key ? "on" : ""}" data-tab="${c.key}">${esc(c.name)}</button>`).join("");
    const cards = S.cat.buildings.filter((b) => b.cat === S.tab && b.key !== "castle").map((b) => {
      const have = countOf(b.key), max = maxCount(b.key, S.k.castle), locked = b.unlock > S.k.castle, maxed = !locked && have >= max;
      const c = buildCost(b.key);
      const allMax = Math.max(...b.counts);
      let overlay = "";
      if (locked) overlay = `<div class="lock">🔒 يفتح بقلعة مستوى ${b.unlock}</div>`;
      else if (maxed) {
        const later = b.counts.findIndex((n) => n > have);
        overlay = `<div class="lock">${later >= 0 ? `✔️ وصلت الحد<br>زيادة بقلعة ${later + 1}` : "✔️ وصلت الحد الأقصى"}</div>`;
      }
      return `<button class="card ${locked ? "locked" : ""} ${maxed ? "maxed" : ""}" data-kind="${b.key}">
        <span class="count">${have}/${locked ? allMax : max}</span>${artHTML(b.key, 1, "art")}
        <b>${esc(b.name)}</b><span class="price">${c.amount ? costHTML(c.res, c.amount) : "مجاني"}</span>
        <span class="time">⏱ ${fmtTime(c.time)}</span>${overlay}</button>`;
    }).join("");
    sheet(`<h2>🛠️ بناء</h2><p class="sub">اختار مبنى وحطه بقريتك. المباني تنفتح مع مستوى القلعة.</p>
      <div class="tabs">${tabs}</div><div class="shop">${cards}</div>`);
  }
  $("sheet-body").addEventListener("click", (e) => {
    const tab = e.target.closest("[data-tab]");
    if (tab) { S.tab = tab.dataset.tab; shopSheet(); return; }
    const card = e.target.closest(".card[data-kind]");
    if (!card) return;
    const kind = card.dataset.kind, b = S.kinds[kind];
    if (b.unlock > S.k.castle) { toast(`🔒 ${b.name} يفتح بقلعة مستوى ${b.unlock}`); return; }
    if (countOf(kind) >= maxCount(kind, S.k.castle)) { toast(reasonText({ reason: "max_count", castle: (b.counts.findIndex((n) => n > countOf(kind)) + 1) || 0 })); return; }
    const c = buildCost(kind);
    if (S.k.res[c.res] < c.amount) { toast("❌ " + reasonText({ reason: "not_enough", res: c.res, need: c.amount - S.k.res[c.res] }), "bad"); return; }
    if (kind !== "builder_hut" && S.k.builders.free < 1) { toast("❌ " + REASONS.no_builder, "bad"); return; }
    startPlace(kind);
  });

  // ─────────── السجل والشرح ───────────
  const EV = {
    created: ["🏰", (e) => `تأسست «${esc(e.name)}»`], build_start: ["🔨", (e) => `بدأ بناء ${nm(e.building)}`],
    built: ["✅", (e) => `اكتمل بناء ${nm(e.building)}`], upgrade_start: ["⬆️", (e) => `بدأ تطوير ${nm(e.building)} لمستوى ${e.level}`],
    upgraded: ["✨", (e) => `${nm(e.building)} صار مستوى ${e.level}`], cancelled: ["✖️", (e) => `انلغى شغل ${nm(e.building)}`],
    cleared: ["🧹", (e) => `انشالت ${nm(e.building)} (+${e.gems} 💎)`],
    trained: ["⚔️", (e) => `جاهز: ${Object.entries(e.troops || {}).map(([k, n]) => `${n} ${tn(k)}`).join(" و ")}`],
    research_start: ["⚗️", (e) => `بدأ تطوير ${tn(e.troop)} لمستوى ${e.level}`], researched: ["🧬", (e) => `${tn(e.troop)} صار مستوى ${e.level}`],
    research_cancelled: ["✖️", (e) => `انلغى تطوير ${tn(e.troop)}`], dismissed: ["👋", (e) => `تسرّح ${e.count} ${tn(e.troop)}`],
    battle: ["⚔️", (e) => `هاجمت «${esc(e.name)}»: ${"⭐".repeat(e.stars) || "بدون نجوم"} ${e.pct}% — غنيمة ${fmt((e.loot || {}).gold || 0)} ذهب و${fmt((e.loot || {}).elixir || 0)} إكسير${e.pve ? "" : ` • 🏆 ${e.trophies >= 0 ? "+" : ""}${e.trophies}`}`],
    siege_built: ["🛠️", (e) => `جاهز بالورشة: ${Object.entries(e.machines || {}).map(([k, n]) => `${n} ${tn(k)}`).join(" و ")}`],
    vip: ["👑", (e) => `تفعّل VIP — لين ${new Date(e.until * 1000).toLocaleDateString("ar")}`],
    raided: ["🛡️", (e) => `«${esc(e.name)}» هاجمك: ${e.pct}% — خسرت ${fmt((e.lost || {}).gold || 0)} ذهب و${fmt((e.lost || {}).elixir || 0)} إكسير • 🏆 ${e.trophies >= 0 ? "+" : ""}${e.trophies}${e.shield ? ` • 🛡️ حماية ${fmtTime(e.shield)}` : ""}`],
  };
  function tn(kind) { return esc(troopName(kind)); }
  function nm(kind) { return esc((spec(kind) || {}).name || kind); }
  async function logSheet() {
    sheet(`<h2>📜 سجل المملكة</h2><p class="sub">جاري التحميل…</p>`);
    try {
      const res = await api("events");
      const rows = res.events.map((e) => { const [i, f] = EV[e.kind] || ["•", () => e.kind]; return `<li><i>${i}</i><span>${f(e)}</span><small>${ago(e.at)}</small></li>`; }).join("");
      sheet(`<h2>📜 سجل المملكة</h2><ul class="log">${rows || "<li>ما فيه شي للحين</li>"}</ul>`);
    } catch (e) { sheet(`<h2>📜 سجل المملكة</h2><p class="why">${esc(reasonText(e))}</p>`); }
  }
  function helpSheet() {
    sheet(`<h2>❓ كيف تلعب</h2><div class="help">
      <p>🏰 <b>القلعة</b> قلب مملكتك — كل ما طورتها تنفتح مباني ومستويات جديدة.</p>
      <p>⛏️ <b>منجم الذهب</b> و 🧪 <b>بئر الإكسير</b> يطلعون موارد كل ساعة حتى وأنت طالع. اضغط على الفقاعة فوقهم عشان تجمع.</p>
      <p>💰 <b>المخازن</b> ترفع الحد الأقصى للموارد — لو امتلأت ما تقدر تجمع زيادة.</p>
      <p>👷 <b>العمّال</b>: كل عامل يشتغل على مبنى واحد. تقدر تبني كوخ عامل إضافي بالجواهر.</p>
      <p>💎 <b>الجواهر</b> تنهي أي شغل فوراً. تحصلها من إزالة النخيل والصخور.</p>
      <p>↔️ اضغط على أي مبنى عشان تطوّره أو تنقله أو تدوّره. اسحب الشاشة للتنقل، وقرّب بإصبعين.</p>
      <p>⚔️ <b>الجيش</b>: الثكنة تدرّب الجنود واحد ورا الثاني (حتى وأنت طالع)، والمعسكرات تحدد كم جندي تقدر تملك. مستوى الثكنة يفتح جنود جدد.</p>
      <p>⚗️ <b>المختبر</b> يطوّر نوع الجندي كله (صحة وضرر أعلى). و📋 <b>التشكيلات</b> تحفظ جيشك المفضل وتدرّب الناقص بضغطة.</p>
      <p>⚔️ <b>الهجوم</b>: «ابحث عن خصم» يجيب لك لاعب بنفس مستواك تقريباً (أو قرية مهجورة). اضغط على الأرض برا المنطقة الحمراء عشان تنزّل جنودك، وبعدين «هجوم!» — المعركة تنحسب بالسيرفر وتتفرج عليها. النجوم: ٥٠٪ • تدمير القلعة • ١٠٠٪.</p>
      <p>🛡️ <b>الدفاع</b>: المدافع والأبراج تضرب المهاجمين، والأسوار تأخرهم، وفخ الرمال مخفي عنهم. أول ٧٢ ساعة عندك حماية — تنتهي لو هاجمت لاعب. ولو انهجمت بقوة تاخذ حماية ١٢–١٦ ساعة. كل هجوم عليك يوصلك تقريره وتقدر تشوف إعادته.</p>
      <p>🛠️ <b>ورشة الحصار</b> (قلعة ٢): تصنع <b>المنجنيق</b> (يهد المدافع والأبراج من أبعد من مداها — الحل لما الدفاعات تبيد جيشك)، و<b>الكبش</b> (يكسر الأسوار ويروح للقلعة)، و<b>مدفع الحصار</b> (يهد أي مبنى). تنزّلها مع جيشك بالهجوم. بشاشة الهجوم الدوائر الحمراء = مدى الدفاعات.</p>
      <p>👑 <b>VIP</b> (بنجوم تلجرام ⭐): قوة جيش +١٥٪، تدريب أسرع، آلة حصار زيادة، عين الصقر (تشوف فخاخ الرمال)، ودرع الرمال (الفخ ما يضر).</p>
      <p class="note">الحين: القرية والموارد (المرحلة 1) + الجيش (المرحلة 2) + الهجوم والدفاع (المرحلة 3) + آلات الحصار و VIP. التحالفات جاية بالمرحلة 4.</p>
    </div>`);
  }
  $("btn-shop").addEventListener("click", () => { haptic("light"); shopSheet(); });
  $("btn-log").addEventListener("click", () => { haptic("light"); logSheet(); });
  $("btn-help").addEventListener("click", () => { haptic("light"); helpSheet(); });
  $("btn-army").addEventListener("click", () => { haptic("light"); if (window.ZKArmy) window.ZKArmy.open(); });
  $("tip-x").addEventListener("click", () => doneTip($("tip").dataset.key));

  // ─────────── المؤقتات ───────────
  function tick() {
    if (!S.k) return;
    const t = now();
    if (S.k.buildings.some((b) => b.job && b.end <= t + 0.3)) refresh();
    if (window.ZKBattle) window.ZKBattle.tick();
    if (window.ZKSiege) {
      window.ZKSiege.tick();
      const due = window.ZKSiege.nextDue();                  // آلة خلص صنعها ← نجيب الحالة
      if (due != null && due <= t + 0.3 && S.siegeDue !== due) { S.siegeDue = due; refresh(); }
    }
    if (window.ZKArmy) {
      window.ZKArmy.tick();
      const due = window.ZKArmy.nextDue();                   // وحدة خلص تدريبها / بحث خلص ← نجيب الحالة (مرة لكل موعد)
      if (due != null && due <= t + 0.3 && S.armyDue !== due) { S.armyDue = due; refresh(); }
    }
    if (S.sel != null && S.mode === "view") {
      const b = S.k.buildings.find((x) => x.id === S.sel);
      if (b) {
        statusLine(b);
        const gemBtn = document.querySelector('#p-actions [data-act="speedup"] small');
        if (gemBtn && b.job) gemBtn.textContent = "💎 " + speedupGems(b.end - t);
        const colBtn = document.querySelector('#p-actions [data-act="collect"] small');
        if (colBtn) colBtn.textContent = fmt(storedNow(b));
      }
    }
  }

  // ─────────── التشغيل ───────────
  function show(id) { for (const s of ["boot", "create", "game"]) $(s).classList.toggle("hidden", s !== id); }
  function enterGame(res) {
    show("game");
    if (!village) {
      village = window.ZKVillage.create($("village"), {
        grid: S.cat.grid, sizeOf, fits, sprites: S.cat.images || [], troopSprites: S.cat.troop_images || [],
        troopEmoji: (kind) => (((S.cat.troops || []).concat(S.cat.siege || []).find((t) => t.key === kind)) || {}).emoji || "⚔️",
        nameOf: (b) => (spec(b.kind) || {}).name || "", emojiOf: (kind) => (spec(kind) || {}).emoji || "🏠",
        producesOf: (kind) => (S.kinds[kind] || {}).produces,
        onTap: select, onTapEmpty: deselect, onCollect: doCollect,
        onGhostMove: (g) => { $("pb-sub").textContent = g.ok ? "اسحب المبنى أو اضغط مكان فاضي" : "❌ المكان مو فاضي"; $("pb-sub").classList.toggle("bad", !g.ok); },
      });
      village.setClock(now);
      window.zkVillage = village;                    // (اختبارات الواجهة)
    }
    apply(res);
    const castle = S.k.buildings.find((b) => b.kind === "castle");
    if (castle) village.centerOn(castle.x, castle.y, 4);
    showTip();
    if (!S.timer) {
      S.timer = setInterval(tick, 500);
      setInterval(() => { if (!document.hidden) refresh(); }, 60000);        // (بالخلفية ما نطلب شي)
      document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });   // رجع ← آخر حالة فوراً
    }
  }
  let nameTimer = 0, nameSeq = 0;
  function createScreen() {
    show("create");
    const input = $("c-name"), hint = $("c-hint"), go = $("c-go");
    input.addEventListener("input", () => {
      clearTimeout(nameTimer); go.disabled = true;
      const value = input.value.trim();
      if (!value) { hint.textContent = "٣ إلى ٢٤ حرف — عربي أو إنجليزي"; hint.className = "hint"; return; }
      const seq = ++nameSeq;
      nameTimer = setTimeout(async () => {
        try {
          const r = await api("check_name", { name: value });
          if (seq !== nameSeq) return;
          hint.textContent = r.available ? "✅ الاسم متاح" : "❌ " + reasonText(r);
          hint.className = "hint " + (r.available ? "ok" : "bad"); go.disabled = !r.available;
        } catch (e) { hint.textContent = "❌ " + reasonText(e); hint.className = "hint bad"; }
      }, 350);
    });
    go.addEventListener("click", async () => {
      go.disabled = true;
      try {
        const res = await api("create", { rid: rid(), name: input.value.trim() }, true);
        haptic("ok");
        enterGame(res);
        toast(`🎉 حيّاك! «${res.kingdom.name}» صارت مملكتك`, "good");
      } catch (e) { hint.textContent = "❌ " + reasonText(e); hint.className = "hint bad"; go.disabled = false; }
    });
  }
  async function boot() {
    try {
      if (tg) {
        tg.ready(); tg.expand();
        if (tg.setHeaderColor) tg.setHeaderColor("#2a180c");
        if (tg.setBackgroundColor) tg.setBackgroundColor("#1d140b");
        if (tg.disableVerticalSwipes) tg.disableVerticalSwipes();
      }
    } catch (_) { /* نسخة تلجرام قديمة */ }
    $("boot-retry").classList.add("hidden");
    if (!tg || !tg.initData) { $("boot-text").textContent = "افتح اللعبة من زر «🏰 مملكة زينا» بالبوت 🔐"; return; }
    $("boot-text").textContent = "جاري فتح بوابات المملكة…";
    try {
      const [cat, me] = await Promise.all([api("catalog"), api("me")]);
      S.cat = cat;
      for (const b of cat.buildings) S.kinds[b.key] = b;
      for (const o of cat.obstacles) S.obst[o.key] = o;
      if (me.kingdom) enterGame(me); else createScreen();
    } catch (e) {
      if (e && e.stack) console.error(e);               // خلل بالواجهة نفسها (مو رد من السيرفر)
      $("boot-text").textContent = reasonText(e);
      $("boot-retry").classList.remove("hidden");
    }
  }
  $("boot-retry").addEventListener("click", boot);
  window.ZK = { state: () => S, refresh };
  if (window.ZKArmy) {
    window.ZKArmy.init({ S, api, apply, sheet, closeSheet, deselect, toast, fail, haptic, fmt, fmtTime, esc, ico, costHTML, rid, speedupGems, now,
      reasonText, refresh, village: () => village });
  }
  if (window.ZKBattle) {
    window.ZKBattle.init({ S, api, apply, sheet, closeSheet, toast, fail, haptic, fmt, fmtTime, esc, ico, costHTML, rid, now,
      reasonText, refresh, village: () => village });
  }
  for (const mod of [window.ZKSiege, window.ZKVip]) {
    if (mod) mod.init({ S, api, apply, sheet, closeSheet, deselect, toast, fail, haptic, fmt, fmtTime, esc, ico, costHTML, rid, speedupGems,
      now, reasonText, refresh, village: () => village });
  }
  boot();
})();
