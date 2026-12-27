"use strict";
/* ZEENA KINGDOM — الواجهة. كل شي حساس بالسيرفر؛ هنا عرض ونية بس. */
(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  const $ = (id) => document.getElementById(id);
  const S = { cat: null, map: null, k: null, seen: [], view: "kingdom", draft: { step: 0 } };
  const TILE = { g: "#7fae5e", f: "#3e7a45", F: "#a9c35a", m: "#857b70", w: "#2f6aa3", n: "#e8d9a6",
    G: "#d9b23f", I: "#9aa4ae", S: "#bba98e", E: "#a56cc9" };
  const TILE_ICON = { G: "🪙", I: "⛓️", S: "🪨", E: "💎", m: "⛰️", f: "🌲" };
  const REASONS = {
    auth: "افتح اللعبة من زر البوت 🙏", auth_expired: "انتهت الجلسة — سكّر اللعبة وافتحها من البوت من جديد",
    rate: "شوي شوي 😅 طلبات كثير ورا بعض", banned: "حسابك موقوف من اللعبة", server: "صار خطأ بالسيرفر، جرّب بعد شوي",
    network: "النت مقطوع؟ جرّب مرة ثانية", bad_request: "طلب غير صحيح", conflict: "صار تعارض، جرّب مرة ثانية",
    name_short: "الاسم قصير", name_long: "الاسم طويل", name_chars: "استخدم حروف وأرقام بس",
    name_letters: "لازم الاسم فيه حروف", name_reserved: "هالاسم محجوز", name_taken: "فيه مملكة بنفس الاسم أو اسم يشبهه",
    already_have: "عندك مملكة أصلاً 👑", spot_taken: "قريب من مملكة ثانية — ابعد شوي", spot_edge: "قريب من طرف العالم",
    spot_neutral: "هذي أرض الحياد — ما ينبنى فيها", spot_terrain: "ما ينبنى على الماء أو الجبال أو الموارد",
    bad_spot: "اختار موقع", world_full: "العالم امتلأ", not_found: "ما لقيناها",
    no_kingdom: "ما عندك مملكة", in_progress: "هذا المبنى يتطوّر الحين ⏳ انتظر يخلص",
    queue_full: "كل عمّال البناء مشغولين 👷 انتظر يخلص التطوير الحالي", max_level: "وصل لأعلى مستوى 🌟",
    need_castle: "تحتاج تطوّر القلعة أول 🏰", no_resources: "مواردك ما تكفي 💰",
    not_building: "ما فيه تطوير شغال لهذا المبنى (يمكن خلص) ✅",
    need_barracks: "تحتاج تطوّر الثكنات أول ⚔️", batch_too_big: "الدفعة أكبر من طاقة الثكنات",
    train_queue_full: "طابور التدريب مليان ⏳ انتظر تخلص دفعة", hungry: "الجيش جوعان 🌾 — وفّر غذاء قبل التدريب",
    not_training: "ما فيه دفعة تدريب بهذا الرقم (يمكن خلصت) ✅", self_attack: "ما تهاجم مملكتك 😅",
    target_protected: "هالمملكة تحت حماية المبتدئ 🛡️", target_shielded: "هالمملكة عليها درع بعد خسارة كبيرة 🛡️",
    too_weak: "هالمملكة أضعف منك بكثير — ما ينفع تهاجمها", attack_limit: "هاجمتها 3 مرات اليوم — ارجع بكرة",
    no_units: "اختار جنود للهجوم", not_enough_units: "ما عندك جنود بهالعدد", cant_attack_with: "المدافعين للدفاع بس 🏯",
    attack_cooldown: "جيشك يرتاح بعد آخر هجوم ⏳ (دفاعك شغال عادي)",
    shop_limit: "خلص حدّك اليومي من هالغرض 🛒", shop_cooldown: "اشتريته قريب — انتظر شوي ⏳",
    boost_active: "عندك تعزيز شغال بنفس النوع ⏳ انتظر يخلص", already_protected: "مملكتك محمية أصلاً 🛡️",
    nothing_to_speed: "ما فيه شي شغال تسرّعه ⏩", storage_full: "المخزن ما يكفي 📦 طوّر الخزينة أو اصرف من الموارد",
  };
  const TIPS = {
    kingdom: ["🏰 مملكتي", "هنا كل شي عن مملكتك: الموارد، المباني، الجيش، والقوة العامة.<br>" +
      "مملكتك محفوظة بالسيرفر وتكمل حتى وأنت طالع — ارجع متى ما بغيت تلقاها مثل ما تركتها.<br>" +
      "🛡️ الحماية تمنع أحد يهاجمك بأول أيامك."],
    army: ["⚔️ الجيش", "اضغط أي وحدة تشوف قوتها ودرّب منها (الثكنات تحدد أكبر دفعة وسرعتها).<br>" +
      "كل جندي ياكل غذاء بالساعة — انتبه للمزارع.<br>" +
      "للهجوم: افتح الخريطة واضغط مملكة ← «⚔️ هجوم». المعركة لحظية من السيرفر، الخسائر محدودة، ولا تنمحي مملكة أبداً.<br>" +
      "⏳ بعد كل هجوم تنتظر 30 دقيقة قبل الهجوم الجاي — بس <b>دفاعك شغال دايم</b> حتى وأنت تنتظر."],
    shop: ["🛒 متجر زينا", "تشتري <b>بموارد مملكتك</b> (ذهب وحديد…) — ما له علاقة ببنك زينا ولا النقاط.<br>" +
      "⚔️ الأسلحة والدروع تقوّي جيشك بالمعارك لوقت محدد، 🏳️ راية السلام تحميك 3 ساعات (تنشال لو هاجمت)، " +
      "⏩ التسريع ينقّص وقت البناء والتدريب، و📦 الصناديق تبدّل ذهب بموارد.<br>" +
      "السعر يكبر مع مستوى قلعتك، وكل غرض له حد يومي عشان تبقى اللعبة عادلة."],
    map: ["🗺️ خريطة العالم", "اسحب بإصبعك للتنقل، وكبّر وصغّر بإصبعين أو بالأزرار.<br>" +
      "🏰 تبدأ داخل مدينتك: مبانيك على الأرض بمستوياتها، والعمّال يشيلون الموارد والجنود يتدربون — <b>اضغط أي مبنى</b> تطوّره أو تدرّب منه، والأرض الفاضية تبني فيها.<br>" +
      "صغّر الخريطة (أو ⌖) تطلع للعالم: كل لون أرض مملكة، اضغط أي قلعة تشوف معلوماتها، واضغط قلعتك ترجع لمدينتك.<br>" +
      "الوسط الذهبي «أرض الحياد»، والمربعات اللامعة موارد طبيعية للتوسع."],
  };
  const reason = (r) => REASONS[r] || REASONS.server;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const haptic = (t) => { try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(t || "light"); } catch (e) { /* */ } };
  function rid() {
    const a = new Uint8Array(12); (window.crypto || window.msCrypto).getRandomValues(a);
    return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  function toast(text) {
    const t = $("toast"); t.textContent = text; t.classList.remove("hidden");
    clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.add("hidden"), 2600);
  }
  function show(id) {
    for (const s of document.querySelectorAll(".screen")) s.classList.toggle("hidden", s.id !== id);
  }
  async function api(action, body) {
    let res;
    try {
      res = await fetch("api/" + action, { method: "POST", headers: { "Content-Type": "application/json",
        "X-Init-Data": (tg && tg.initData) || "" }, body: JSON.stringify(body || {}) });
    } catch (e) { throw new Error("network"); }
    let data = null;
    try { data = await res.json(); } catch (e) { throw new Error("server"); }
    if (!data || !data.ok) { const err = new Error((data && data.reason) || "server"); err.data = data || {}; throw err; }
    return data;
  }
  const factionOf = (key) => (S.cat.factions.find((f) => f.key === key) || { name: "—", emblem: "", color: "#777" });

  /* ═══════════ رسم القلعة (SVG بلون المملكة) ═══════════ */
  function castleSVG(color, emblem, level) {
    const towers = Math.min(2 + Math.floor((level || 1) / 3), 4);
    let t = "";
    const w = 300, base = 150, step = w / (towers + 1);
    for (let i = 1; i <= towers; i++) {
      const x = i * step - 20, h = (i === Math.ceil(towers / 2) || (towers % 2 === 0 && i === towers / 2 + 1)) ? 110 : 85;
      t += `<rect x="${x}" y="${base - h}" width="40" height="${h}" fill="url(#st)" stroke="#2a2118" stroke-width="2"/>` +
        `<path d="M${x - 4} ${base - h} h48 v-10 h-8 v6 h-8 v-6 h-8 v6 h-8 v-6 h-8 v6 h-8 v-6 h-8z" fill="#9c8b74" stroke="#2a2118" stroke-width="2"/>` +
        `<rect x="${x + 14}" y="${base - h + 22}" width="12" height="18" rx="6" fill="#2a1d10"/>` +
        `<line x1="${x + 20}" y1="${base - h - 10}" x2="${x + 20}" y2="${base - h - 46}" stroke="#3a2f24" stroke-width="3"/>` +
        `<path d="M${x + 21} ${base - h - 46} q16 6 30 0 v18 q-14 6 -30 0z" fill="${color}"/>`;
    }
    return `<svg viewBox="0 0 300 190" xmlns="http://www.w3.org/2000/svg">
      <defs><linearGradient id="st" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#cdbb9e"/><stop offset="1" stop-color="#8f7d64"/></linearGradient></defs>
      <ellipse cx="150" cy="176" rx="140" ry="12" fill="#0005"/>
      <path d="M10 178 q140 -40 280 0z" fill="#4f7a3a"/>
      ${t}
      <rect x="40" y="96" width="220" height="64" fill="url(#st)" stroke="#2a2118" stroke-width="2"/>
      <path d="M36 96 h228 v-10 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6 h-12 v6 h-12 v-6z" fill="#9c8b74" stroke="#2a2118" stroke-width="2"/>
      <path d="M128 160 v-30 a22 22 0 0 1 44 0 v30z" fill="#3b2714" stroke="#2a2118" stroke-width="2"/>
      <circle cx="150" cy="118" r="0"/>
      <rect x="132" y="70" width="36" height="34" rx="6" fill="${color}" stroke="#2a2118" stroke-width="2"/>
      <text x="150" y="95" font-size="22" text-anchor="middle">${esc(emblem)}</text>
    </svg>`;
  }

  /* ═══════════ قلاع الخريطة: شكل القلعة يكبر مع مستواها (5 أطوار) + علم المملكة بشعارها ═══════════ */
  const castleStage = (level) => (level >= 15 ? 5 : level >= 10 ? 4 : level >= 6 ? 3 : level >= 3 ? 2 : 1);
  const STAGE_NAME = ["", "حصن صغير", "حصن بأبراج", "قلعة بسور", "قلعة كبيرة", "قلعة ملكية"];
  function drawCastle(ctx, cx, by, size, color, stage, emblem) {
    // cx = الوسط، by = خط الأرض، size = العرض. كله Path بسيط (خفيف على الجوال)
    const u = size / 10, stone = "#cdbb9e", dark = "#2a2118", roof = stage >= 5 ? "#e6b85c" : color;
    ctx.lineWidth = Math.max(1, u * 0.35); ctx.strokeStyle = dark;
    const block = (x, w, h) => {                       // برج/جدار بشرفات
      ctx.fillStyle = stone; ctx.fillRect(x, by - h, w, h); ctx.strokeRect(x, by - h, w, h);
      const n = Math.max(2, Math.round(w / (u * 1.2))), cw = w / (n * 2 - 1);
      ctx.fillStyle = "#9c8b74";
      for (let i = 0; i < n; i++) { ctx.fillRect(x + i * 2 * cw, by - h - u * 0.7, cw, u * 0.7); ctx.strokeRect(x + i * 2 * cw, by - h - u * 0.7, cw, u * 0.7); }
    };
    const cone = (x, w, top) => {                      // سقف مخروطي بلون المملكة
      ctx.fillStyle = roof; ctx.beginPath(); ctx.moveTo(x - u * 0.3, top); ctx.lineTo(x + w / 2, top - w * 0.9); ctx.lineTo(x + w + u * 0.3, top); ctx.closePath(); ctx.fill(); ctx.stroke();
    };
    ctx.fillStyle = "rgba(0,0,0,.35)"; ctx.beginPath(); ctx.ellipse(cx, by, size * 0.55, u * 0.9, 0, 0, Math.PI * 2); ctx.fill();
    const keepW = u * (stage >= 3 ? 3.6 : 3), keepH = u * (3 + stage * 0.9);
    if (stage >= 3) block(cx - u * 4.6, u * 9.2, u * 3);              // السور
    if (stage >= 2) {                                                   // برجين جانبيين
      const tw = u * 1.8, th = u * (3.2 + stage * 0.5);
      for (const x of [cx - u * 4.8, cx + u * 3]) { block(x, tw, th); if (stage >= 4) cone(x, tw, by - th - u * 0.7); }
    }
    if (stage >= 4) for (const x of [cx - u * 2.9, cx + u * 1.6]) block(x, u * 1.3, u * (4 + stage * 0.4));
    block(cx - keepW / 2, keepW, keepH);                                // البرج الرئيسي
    if (stage >= 3) cone(cx - keepW / 2, keepW, by - keepH - u * 0.7);
    ctx.fillStyle = "#3b2714"; ctx.fillRect(cx - u * 0.7, by - u * 1.8, u * 1.4, u * 1.8);   // البوابة
    const poleTop = by - keepH - (stage >= 3 ? keepW * 0.9 : 0) - u * 4.2, poleX = cx + u * 0.1;
    ctx.strokeStyle = dark; ctx.lineWidth = Math.max(1, u * 0.3);
    ctx.beginPath(); ctx.moveTo(poleX, by - keepH - u * 0.7); ctx.lineTo(poleX, poleTop); ctx.stroke();
    const fw = u * 3.4, fh = u * 2.2;                                   // العلم بلون المملكة وشعارها
    ctx.fillStyle = color; ctx.beginPath(); ctx.moveTo(poleX, poleTop); ctx.lineTo(poleX + fw, poleTop + fh * 0.15);
    ctx.lineTo(poleX + fw * 0.85, poleTop + fh * 0.55); ctx.lineTo(poleX + fw, poleTop + fh); ctx.lineTo(poleX, poleTop + fh); ctx.closePath(); ctx.fill(); ctx.stroke();
    if (emblem && size >= 26) { ctx.font = `${Math.floor(fh * 0.8)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(emblem, poleX + fw * 0.45, poleTop + fh * 0.55); }
    return poleTop;
  }

  /* ═══════════ الخريطة ═══════════ */
  const CITY_S = 34;                                    // من هالتكبير وفوق ← المملكة تتوسّع لمدينة (مباني وناس)
  const CITY_ZOOM = 110;                                // تكبير «ادخل مدينتي»
  class WorldMap {
    constructor(canvas, opts) {
      this.c = canvas; this.ctx = canvas.getContext("2d"); this.opts = opts || {};
      this.cam = { x: 48, y: 48, s: 9 }; this.pointers = new Map(); this.sel = null;
      this.bind();
      new ResizeObserver(() => this.resize()).observe(canvas);
    }
    setData(map) {
      this.map = map;
      const off = document.createElement("canvas"); off.width = map.w; off.height = map.h;
      const o = off.getContext("2d"), img = o.createImageData(map.w, map.h);
      for (let i = 0; i < map.terrain.length; i++) {
        const hex = TILE[map.terrain[i]] || "#000", p = i * 4;
        img.data[p] = parseInt(hex.substr(1, 2), 16); img.data[p + 1] = parseInt(hex.substr(3, 2), 16);
        img.data[p + 2] = parseInt(hex.substr(5, 2), 16); img.data[p + 3] = 255;
      }
      o.putImageData(img, 0, 0); this.terrainImg = off;
      this.owner = new Map();                      // مربع ← مملكة (الأرض حول العاصمة)
      for (const k of map.kingdoms) for (let dy = -k.r; dy <= k.r; dy++) for (let dx = -k.r; dx <= k.r; dx++) this.owner.set((k.y + dy) * map.w + k.x + dx, k);
      this.draw();
    }
    resize() {
      const r = this.c.getBoundingClientRect(), d = window.devicePixelRatio || 1;
      if (!r.width) return;
      this.c.width = Math.round(r.width * d); this.c.height = Math.round(r.height * d); this.dpr = d; this.draw();
    }
    center(x, y, s) { this.cam.x = x + 0.5; this.cam.y = y + 0.5; if (s) this.cam.s = s; this.clamp(); this.draw(); }
    zoom(f, px, py) {
      const before = this.toTile(px, py), s = Math.max(3, Math.min(this.opts.maxZoom || 44, this.cam.s * f));
      this.cam.s = s; const after = this.toTile(px, py);
      this.cam.x += before.x - after.x; this.cam.y += before.y - after.y; this.clamp(); this.draw();
    }
    flyTo(x, y, s, ms) {                                // حركة ناعمة للكاميرا (دخول المدينة)
      const a = { ...this.cam }, b = { x: x + 0.5, y: y + 0.5, s }, t0 = performance.now(), dur = ms || 450;
      const step = (ts) => {
        const p = Math.max(0, Math.min(1, (ts - t0) / dur)), e = 1 - Math.pow(1 - p, 3);
        this.cam.x = a.x + (b.x - a.x) * e; this.cam.y = a.y + (b.y - a.y) * e;
        this.cam.s = Math.exp(Math.log(a.s) + (Math.log(b.s) - Math.log(a.s)) * e);
        this.clamp(); this.draw();
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    }
    animate() {                                         // حركة الناس بالمدينة: ~20 إطار/ثانية وبس لما المدينة ظاهرة
      if (this.raf) return;
      this.raf = requestAnimationFrame((ts) => {
        this.raf = null;
        if (!this.cityOn || document.hidden || (this.opts.active && !this.opts.active())) return;
        if (ts - (this.lastFrame || 0) >= 50) { this.lastFrame = ts; this.draw(); } else this.animate();
      });
    }
    clamp() { if (!this.map) return; this.cam.x = Math.max(0, Math.min(this.map.w, this.cam.x)); this.cam.y = Math.max(0, Math.min(this.map.h, this.cam.y)); }
    toTile(px, py) {
      const W = this.c.width / (this.dpr || 1), H = this.c.height / (this.dpr || 1);
      if (px == null) { px = W / 2; py = H / 2; }
      return { x: this.cam.x + (px - W / 2) / this.cam.s, y: this.cam.y + (py - H / 2) / this.cam.s };
    }
    bind() {
      const c = this.c; let moved = 0, start = null, pinch = null;
      c.addEventListener("pointerdown", (e) => { c.setPointerCapture(e.pointerId); this.pointers.set(e.pointerId, { x: e.offsetX, y: e.offsetY }); moved = 0; start = { x: e.offsetX, y: e.offsetY }; pinch = null; });
      c.addEventListener("pointermove", (e) => {
        const p = this.pointers.get(e.pointerId); if (!p) return;
        if (this.pointers.size === 2) {
          const [a, b] = [...this.pointers.values()];
          const da = Math.hypot(a.x - b.x, a.y - b.y); p.x = e.offsetX; p.y = e.offsetY;
          const [a2, b2] = [...this.pointers.values()], db = Math.hypot(a2.x - b2.x, a2.y - b2.y);
          if (pinch !== null && da > 0) this.zoom(db / da, (a2.x + b2.x) / 2, (a2.y + b2.y) / 2);
          pinch = db; moved += 10; return;
        }
        const dx = e.offsetX - p.x, dy = e.offsetY - p.y; p.x = e.offsetX; p.y = e.offsetY;
        moved += Math.abs(dx) + Math.abs(dy);
        this.cam.x -= dx / this.cam.s; this.cam.y -= dy / this.cam.s; this.clamp(); this.draw();
      });
      const up = (e) => {
        this.pointers.delete(e.pointerId);
        if (moved < 8 && start && this.pointers.size === 0) {
          const hit = (this.hits || []).find((h) => start.x >= h.x0 && start.x <= h.x1 && start.y >= h.y0 && start.y <= h.y1);
          if (hit && this.opts.onBuilding) { this.opts.onBuilding(hit.kind); start = null; return; }
          const t = this.toTile(start.x, start.y), x = Math.floor(t.x), y = Math.floor(t.y);
          if (this.map && x >= 0 && y >= 0 && x < this.map.w && y < this.map.h && this.opts.onTap) this.opts.onTap(x, y, this.owner.get(y * this.map.w + x));
        }
        start = null;
      };
      c.addEventListener("pointerup", up); c.addEventListener("pointercancel", up);
      c.addEventListener("wheel", (e) => { e.preventDefault(); this.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.offsetX, e.offsetY); }, { passive: false });
    }
    draw() {
      if (!this.map || !this.dpr) return;
      const ctx = this.ctx, d = this.dpr, W = this.c.width / d, H = this.c.height / d, s = this.cam.s, m = this.map;
      ctx.setTransform(d, 0, 0, d, 0, 0); ctx.fillStyle = "#24476b"; ctx.fillRect(0, 0, W, H);
      const ox = W / 2 - this.cam.x * s, oy = H / 2 - this.cam.y * s;
      ctx.imageSmoothingEnabled = false; ctx.drawImage(this.terrainImg, ox, oy, m.w * s, m.h * s);
      const x0 = Math.max(0, Math.floor(-ox / s)), y0 = Math.max(0, Math.floor(-oy / s));
      const x1 = Math.min(m.w, Math.ceil((W - ox) / s)), y1 = Math.min(m.h, Math.ceil((H - oy) / s));
      if (s >= 14) {                                    // أيقونات الموارد والتضاريس
        ctx.font = `${Math.floor(s * 0.62)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
          const ic = TILE_ICON[m.terrain[y * m.w + x]]; if (ic && (s >= 22 || "GISE".includes(m.terrain[y * m.w + x]))) ctx.fillText(ic, ox + (x + 0.5) * s, oy + (y + 0.5) * s);
        }
      }
      if (s >= 8) {                                     // شبكة خفيفة
        ctx.strokeStyle = "rgba(0,0,0,.10)"; ctx.lineWidth = 1; ctx.beginPath();
        for (let x = x0; x <= x1; x++) { ctx.moveTo(ox + x * s, oy + y0 * s); ctx.lineTo(ox + x * s, oy + y1 * s); }
        for (let y = y0; y <= y1; y++) { ctx.moveTo(ox + x0 * s, oy + y * s); ctx.lineTo(ox + x1 * s, oy + y * s); }
        ctx.stroke();
      }
      const cx = (m.w - 1) / 2, n = m.neutral;          // أرض الحياد
      ctx.strokeStyle = "#f7d98b"; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
      ctx.strokeRect(ox + (Math.ceil(cx - n)) * s, oy + (Math.ceil(cx - n)) * s, (2 * n + 1) * s, (2 * n + 1) * s); ctx.setLineDash([]);
      if (s >= 6) { ctx.font = `bold ${Math.max(11, s * 0.9)}px sans-serif`; ctx.fillStyle = "#5b4316"; ctx.textAlign = "center"; ctx.fillText("⚖️ أرض الحياد", ox + (cx + 0.5) * s, oy + (cx + 0.5) * s); }
      const castles = [], hits = [], city = s >= CITY_S, t = performance.now() / 1000;
      let cityOn = false;
      for (const k of m.kingdoms) {                     // أراضي الممالك وحدودها (تكبر مع القلعة)
        const r = k.r, px = ox + (k.x - r) * s, py = oy + (k.y - r) * s, size = (2 * r + 1) * s;
        if (px > W || py > H || px + size < 0 || py + size + s * 3 < 0) continue;
        const mine = S.k && k.id === S.k.id;
        ctx.fillStyle = k.c + "55"; ctx.fillRect(px, py, size, size);
        ctx.strokeStyle = k.c; ctx.lineWidth = Math.max(1.5, s / 7); ctx.setLineDash([Math.max(3, s / 2), Math.max(2, s / 4)]);
        ctx.strokeRect(px, py, size, size); ctx.setLineDash([]);
        if (mine) { ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.strokeRect(px - 2, py - 2, size + 4, size + 4); }
        const kx = ox + (k.x + 0.5) * s, ky = oy + (k.y + 0.5) * s, stage = castleStage(k.l || 1);
        castles.push({ id: k.id, stage, x: k.x, y: k.y, r, city });
        let labelY = ky + Math.max(5, s * 0.5) + 10;
        if (city && window.ZKCity) {                    // قريب ← المملكة تتوسّع: مباني حقيقية حسب مستوياتها + ناس يشتغلون
          const half = (r + 0.5) * s, B = {};
          if (mine) for (const b of S.k.buildings || []) B[b.kind] = b.level;
          const units = {};
          if (mine) for (const u of S.k.units || []) units[u.kind] = u.count;
          const stats = {};
          const got = window.ZKCity.draw(ctx, { cx: kx, cy: ky, half, color: k.c, emblem: k.e, castle: k.l || 1, t, now: nowSec(),
            buildings: mine ? B : null, queue: mine ? S.k.queue : [], units, stats, drawCastle, castleStage,
            emoji: this.emoji || (this.emoji = Object.fromEntries(S.cat.buildings.map((b) => [b.key, b.emoji]))),
            locks: this.locks || (this.locks = Object.fromEntries(S.cat.buildings.map((b) => [b.key, b.castle]))) });
          if (mine) { hits.push(...got); this.c.city = { kinds: got.map((h) => h.kind), people: stats.people || 0, half }; }
          cityOn = true;
          labelY = ky - half - 12;
        } else if (s >= 6) {                                  // قلعة حقيقية (تكبر مع المستوى) + علم بشعار المملكة
          const cw = Math.max(16, s * (1.8 + stage * 0.15)), base = ky + s * 0.45;
          drawCastle(ctx, kx, base, cw, k.c, stage, k.e);
          labelY = base + 12;
        } else {                                        // بعيد كثير ← نقطة بلون المملكة
          ctx.beginPath(); ctx.arc(kx, ky, Math.max(2.5, s * 0.6), 0, Math.PI * 2); ctx.fillStyle = k.c; ctx.fill();
          ctx.lineWidth = 1.5; ctx.strokeStyle = mine ? "#fff" : "#1c1712"; ctx.stroke();
        }
        if (s >= 12) {
          const tag = k.s ? "🛡️ " : "";
          ctx.font = `bold ${Math.min(14, Math.max(10, s * 0.42))}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.lineWidth = 3; ctx.strokeStyle = "#000a"; const label = `${tag}${mine ? "👑 " : ""}${k.n} • ${k.l || 1}`;
          ctx.strokeText(label, kx, labelY); ctx.fillStyle = "#fff"; ctx.fillText(label, kx, labelY);
        }
      }
      this.c.castles = castles;                         // (اللي انرسم بآخر إطار — للاختبارات)
      this.hits = hits; this.c.hits = hits; this.c.cam = this.cam; this.cityOn = cityOn;
      if (cityOn) this.animate();
      if (this.sel) {                                   // اختيار الموقع
        const { x, y, ok } = this.sel, r = (this.opts.radius || 1);
        ctx.fillStyle = ok ? "rgba(111,207,134,.35)" : "rgba(239,107,91,.35)";
        ctx.fillRect(ox + (x - r) * s, oy + (y - r) * s, (2 * r + 1) * s, (2 * r + 1) * s);
        ctx.strokeStyle = ok ? "#6fcf86" : "#ef6b5b"; ctx.lineWidth = 3;
        ctx.strokeRect(ox + (x - r) * s, oy + (y - r) * s, (2 * r + 1) * s, (2 * r + 1) * s);
        ctx.font = `${Math.max(12, s * 0.8)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(ok ? "🏰" : "✖", ox + (x + 0.5) * s, oy + (y + 0.5) * s);
      }
    }
  }

  /* نفس شروط السيرفر (للعرض بس — السيرفر يتأكد من جديد) */
  function spotProblem(x, y) {
    const m = S.map, r = S.cat.rules;
    if (x < r.edge || y < r.edge || x >= m.w - r.edge || y >= m.h - r.edge) return "spot_edge";
    const t = m.terrain[y * m.w + x];
    if (t === "n") return "spot_neutral";
    if (!"gfF".includes(t)) return "spot_terrain";
    if (m.kingdoms.some((k) => Math.max(Math.abs(k.x - x), Math.abs(k.y - y)) < r.spacing)) return "spot_taken";
    return null;
  }

  /* ═══════════ الإنشاء ═══════════ */
  const STEPS = 6;
  let pickMap = null, nameTimer = null;
  function renderStep() {
    const d = S.draft;
    for (const el of document.querySelectorAll(".step")) el.classList.toggle("hidden", Number(el.dataset.step) !== d.step);
    $("steps-fill").style.width = ((d.step + 1) / STEPS * 100) + "%";
    $("steps-label").textContent = `الخطوة ${d.step + 1} من ${STEPS}`;
    $("step-back").classList.toggle("hidden", d.step === 0);
    $("step-next").textContent = d.step === STEPS - 1 ? "👑 أسّس المملكة" : "التالي ←";
    $("step-next").disabled = !stepReady();
    if (d.step === 2) $("color-preview").innerHTML = `<div class="summary"><div class="s-emb" style="background:${d.color}">${esc(d.emblem)}</div></div>`;
    if (d.step === 4) openPick();
    if (d.step === 5) summary();
  }
  function stepReady() {
    const d = S.draft;
    return [d.nameOk, !!d.emblem, !!d.color, !!d.faction, d.x != null && !spotProblem(d.x, d.y), true][d.step];
  }
  function buildCreate() {
    const d = S.draft, r = S.cat.rules;
    $("name-limits").textContent = `${r.name_min}–${r.name_max}`;
    $("name-input").addEventListener("input", () => {
      d.nameOk = false; d.name = $("name-input").value; renderStep();
      const st = $("name-status"); st.className = "status"; st.textContent = "…";
      clearTimeout(nameTimer);
      nameTimer = setTimeout(async () => {
        const asked = d.name;
        try {
          const res = await api("check_name", { name: asked });
          if (asked !== d.name) return;
          d.nameOk = res.available; st.className = "status " + (res.available ? "ok" : "bad");
          st.textContent = res.available ? `✅ «${res.name}» متاح` : "❌ " + reason(res.reason);
        } catch (e) { st.className = "status bad"; st.textContent = "❌ " + reason(e.message); }
        renderStep();
      }, 450);
    });
    const em = $("emblems");
    for (const e of S.cat.emblems) {
      const b = document.createElement("button"); b.textContent = e;
      b.onclick = () => { d.emblem = e; for (const x of em.children) x.classList.toggle("sel", x === b); haptic(); renderStep(); };
      em.appendChild(b);
    }
    const co = $("colors");
    for (const c of S.cat.colors) {
      const b = document.createElement("button"); b.style.background = c;
      b.onclick = () => { d.color = c; for (const x of co.children) x.classList.toggle("sel", x === b); haptic(); renderStep(); };
      co.appendChild(b);
    }
    const fa = $("factions");
    for (const f of S.cat.factions) {
      const b = document.createElement("button"); b.className = "faction";
      b.innerHTML = `<div class="f-emb" style="background:${f.color}">${esc(f.emblem)}</div><div><b>${esc(f.name)}</b>` +
        `<span class="muted small">${esc(f.motto)} • ${f.members} مملكة</span></div>`;
      b.onclick = () => { d.faction = f.key; for (const x of fa.children) x.classList.toggle("sel", x === b); haptic(); renderStep(); };
      fa.appendChild(b);
    }
    $("step-back").onclick = () => { d.step = Math.max(0, d.step - 1); renderStep(); };
    $("step-next").onclick = () => { if (d.step < STEPS - 1) { d.step++; renderStep(); } else found(); };
    $("suggest-btn").onclick = async () => {
      try { const p = await api("suggest"); choose(p.x, p.y); pickMap.center(p.x, p.y, 14); } catch (e) { toast(reason(e.message)); }
    };
  }
  function choose(x, y) {
    const d = S.draft, p = spotProblem(x, y);
    d.x = x; d.y = y; pickMap.sel = { x, y, ok: !p }; pickMap.draw();
    const st = $("spot-status"); st.className = "status " + (p ? "bad" : "ok");
    st.textContent = p ? "❌ " + reason(p) : `✅ موقع ممتاز (${x}، ${y}) — ${S.cat.terrain[S.map.terrain[y * S.map.w + x]]}`;
    renderStep();
  }
  async function openPick() {
    if (!S.map) S.map = await api("map");
    if (!pickMap) {
      pickMap = new WorldMap($("pick-map"), { radius: 1, onTap: (x, y) => { haptic(); choose(x, y); } });
      pickMap.setData(S.map); pickMap.resize();
      if (S.draft.x == null) { try { const p = await api("suggest"); pickMap.center(p.x, p.y, 10); } catch (e) { pickMap.center(48, 48, 6); } }
      for (const b of document.querySelectorAll("#create .tool")) b.onclick = () => pickMap.zoom(b.dataset.zoom > 0 ? 1.4 : 1 / 1.4);
    }
  }
  function summary() {
    const d = S.draft, f = factionOf(d.faction);
    $("summary").innerHTML = `<div class="s-emb" style="background:${d.color}">${esc(d.emblem)}</div><div>` +
      `<b style="font-size:18px">${esc(d.name.trim())}</b><div class="muted small">${esc(f.emblem)} ${esc(f.name)} • 📍 (${d.x}، ${d.y})</div></div>`;
  }
  async function found() {
    const d = S.draft, btn = $("step-next");
    btn.disabled = true;
    d.rid = d.rid || rid();                          // نفس rid لو انضغط مرتين ← مملكة وحدة
    try {
      const res = await api("create", { rid: d.rid, name: d.name, emblem: d.emblem, color: d.color, faction: d.faction, x: d.x, y: d.y });
      haptic("heavy"); S.k = res.kingdom; S.map = await api("map"); toast("🎉 تأسست مملكتك!"); enterGame();
    } catch (e) {
      toast("❌ " + reason(e.message)); d.rid = null;
      if (e.message === "already_have") return boot();
      if (e.message.startsWith("name_")) { d.step = 0; d.nameOk = false; }
      if (e.message.startsWith("spot_")) { S.map = await api("map").catch(() => S.map); if (pickMap) pickMap.setData(S.map); d.step = 4; }
      renderStep();
    }
  }

  /* ═══════════ اللعبة ═══════════ */
  let worldMap = null, clockTimer = null;
  function enterGame() {
    show("game"); renderKingdom(); setView(S.view); loadReports();
    clearInterval(clockTimer); clockTimer = setInterval(tick, 1000);
  }
  function tick() { renderShield(); tickBuilds(); renderAttackStatus(); }
  /* توقيت الهجوم: الانتظار للهجوم بس — الدفاع ما له انتظار */
  function renderAttackStatus() {
    const k = S.k, el = $("atk-status"); if (!k || !el) return;
    const left = (k.next_attack || 0) - nowSec();
    const atk = left > 0 ? `<span class="chip wait" id="atk-wait">⏳ الهجوم الجاي بعد ${clock(left)}</span>` : `<span class="chip ready" id="atk-ready">⚔️ جاهز للهجوم</span>`;
    const shield = k.shield_until > nowSec() ? `<span class="chip">🛡️ درع ${clock(k.shield_until - nowSec())} (ينشال لو هاجمت)</span>` : "";
    el.innerHTML = atk + `<span class="chip ready">🛡️ دفاعك شغال دايم</span>` + shield + boostChips();
    if (S.view === "shop") { const b = $("shop-boosts"); if (b) b.innerHTML = boostChips() || `<span class="chip">ما عندك تعزيزات شغالة الحين</span>`; }
  }
  /* ═══════════ متجر زينا: السيرفر يحدد السعر والحد وسبب المنع؛ هنا عرض ونية بس ═══════════ */
  function boostChips() {
    return (S.k.boosts || []).filter((b) => b.until > nowSec()).map((b) => {
      const it = S.cat.shop.find((x) => x.key === b.item) || { emoji: "✨", name: b.item };
      return `<span class="chip ready boost">${it.emoji} ${esc(it.name)} ${b.slot === "attack" ? "⚔️" : "🛡️"} +${Math.round(b.pct * 100)}% • ${clock(b.until - nowSec())}</span>`;
    }).join("");
  }
  const priceText = (price, have) => Object.entries(price).map(([r, n]) => `<span class="${have && (have[r] || 0) < n ? "lack" : ""}">${resName(r)} ${fmt(n)}</span>`).join(" • ");
  function renderShop() {
    if (!S.k || !S.k.shop || !$("shop")) return;
    const res = S.k.resources;
    $("shop-wallet").innerHTML = S.cat.resources.filter((r) => r.key !== "gems").map((r) => `<span data-res="${r.key}">${r.emoji} ${fmt(res[r.key])}</span>`).join("");
    renderAttackStatus();
    const state = Object.fromEntries(S.k.shop.map((x) => [x.key, x]));
    $("shop").innerHTML = S.cat.shop_groups.map((g) => {
      const items = S.cat.shop.filter((it) => it.group === g.key && state[it.key]);
      if (!items.length) return "";
      return `<h3>${esc(g.name)}</h3>` + items.map((it) => {
        const st = state[it.key], off = !!st.problem;
        return `<div class="shop-item${off ? " off" : ""}" data-item="${it.key}"><div class="s-i">${it.emoji}</div><div class="s-b">` +
          `<b>${esc(it.name)}</b><div class="s-d">${esc(it.desc)}</div><div class="s-p">${priceText(st.price, res)}</div>` +
          `<div class="s-n">باقي لك اليوم ${st.left} من ${it.per_day}</div>` +
          (off ? `<div class="s-why">${why({ message: st.problem.reason, data: st.problem })}</div>` : "") +
          `</div><button class="btn s-go"${off ? " disabled" : ""}>شراء</button></div>`;
      }).join("");
    }).join("");
    for (const el of document.querySelectorAll(".shop-item")) el.onclick = () => { haptic(); shopSheet(el.dataset.item); };
  }
  function shopSheet(key, busy) {
    const it = S.cat.shop.find((x) => x.key === key), st = (S.k.shop || []).find((x) => x.key === key);
    if (!it || !st) return;
    S.open = null;
    let h = `<div class="b-head"><div class="b-emoji">${it.emoji}</div><div><h3 style="margin:0">${esc(it.name)}</h3><div class="muted small">${esc(it.desc)}</div></div></div>` +
      `<div class="card" style="margin:8px 0"><div class="stat-k">💰 السعر (لقلعتك مستوى ${S.k.level})</div><b class="small">${priceText(st.price, S.k.resources)}</b></div>` +
      `<p class="muted small">باقي لك اليوم ${st.left} من ${it.per_day}</p>`;
    if (st.problem) h += `<div class="b-no" id="shop-why">${why({ message: st.problem.reason, data: st.problem })}</div><button class="btn wide" disabled>شراء</button>`;
    else h += `<div class="card confirm"><b>متأكد؟</b> بينخصم ${priceText(st.price)}</div>` +
      `<div class="b-actions"><button id="shop-back" class="btn ghost">رجوع</button><button id="shop-buy" class="btn"${busy ? " disabled" : ""}>✅ تأكيد الشراء</button></div>`;
    $("sheet-body").innerHTML = h; $("sheet").classList.remove("hidden");
    const back = $("shop-back"), ok = $("shop-buy");
    if (back) back.onclick = () => $("sheet").classList.add("hidden");
    if (ok) ok.onclick = () => buy(key, ok);
  }
  function boughtText(b) {
    const it = S.cat.shop.find((x) => x.key === b.item) || { emoji: "🛒", name: b.item };
    let what = "";
    if (b.slot) what = `${b.slot === "attack" ? "⚔️ هجومك" : "🛡️ دفاعك"} +${Math.round(b.pct * 100)}% لمدة ${clock(b.until - nowSec())}`;
    else if (b.shield_until) what = `🏳️ محمي لمدة ${clock(b.shield_until - nowSec())}`;
    else if (b.saved != null) what = `⏩ وفّرت ${clock(b.saved)}`;
    else if (b.units) what = `⚔️ انضم لجيشك ${unitsText(b.units)}`;
    else if (b.give) what = `📦 وصلك ${refundText(b.give)}`;
    return `${it.emoji} ${it.name}: ${what}`;
  }
  async function buy(key, btn) {
    btn.disabled = true;
    const id = S.pendingBuy && S.pendingBuy.key === key ? S.pendingBuy.rid : rid();      // نفس rid لو النت انقطع (ما ينخصم مرتين)
    S.pendingBuy = { key, rid: id };
    try {
      const res = await api("buy", { rid: id, item: key });
      S.pendingBuy = null; haptic("heavy");
      S.k = res.kingdom; renderKingdom(); renderShop();
      $("sheet").classList.add("hidden");
      toast("✅ " + boughtText(res.bought));
    } catch (e) {
      if (e.message !== "network") S.pendingBuy = null;
      toast("❌ " + why(e));
      try { const st = await api("me"); if (st.kingdom) { S.k = st.kingdom; renderKingdom(); renderShop(); } } catch (_) { /* يكفي التنبيه */ }
      shopSheet(key);
    }
  }
  function renderShield() {
    const k = S.k, el = $("top-shield"), left = (k.protect_until * 1000) - (Date.now() + S.skew);
    if (left <= 0) { el.classList.add("hidden"); return; }
    const h = Math.floor(left / 3600000), m = Math.floor(left / 60000) % 60;
    el.classList.remove("hidden"); el.querySelector("span").textContent = `حماية ${h}س ${m}د`;
  }
  function renderKingdom() {
    const k = S.k, f = factionOf(k.faction);
    document.documentElement.style.setProperty("--kc", k.color);
    $("top-emblem").textContent = k.emblem; $("top-name").textContent = k.name;
    $("top-sub").textContent = `مستوى ${k.level} • ${f.emblem} ${f.name}`;
    $("castle-art").innerHTML = castleSVG(k.color, k.emblem, k.level);
    $("resources").innerHTML = S.cat.resources.map((r) => {
      const rate = Math.round((k.rates || {})[r.key] || 0);
      const cls = rate < 0 ? " neg" : (rate === 0 ? " zero" : "");
      return `<div class="res" data-res="${r.key}"><div class="r-e">${r.emoji}</div><div class="r-v">${fmt(k.resources[r.key])}</div>` +
        `<div class="r-n">${esc(r.name)}</div><div class="r-r${cls}">${rate > 0 ? "+" : ""}${fmt(rate)}/س</div></div>`;
    }).join("");
    renderFood();
    $("st-power").textContent = fmt(k.power); $("st-cities").textContent = k.cities;
    $("st-spot").textContent = `(${k.x}, ${k.y})`; $("st-faction").textContent = `${f.emblem} ${f.name}`;
    renderBuildings();
    renderArmy();
    renderShield();
    renderAttackStatus();
    if (S.view === "shop") renderShop();
  }
  /* المرحلة 2.2: الغذاء — الجيش والسكان ياكلون كل ساعة (الأرقام كلها من السيرفر) */
  function renderFood() {
    const f = S.k.food, el = $("food");
    S.foodEnd = f && f.left != null ? nowSec() + f.left : null;      // يخلص الغذاء والواجهة مفتوحة ← آخر حالة من السيرفر
    if (!f) { el.classList.add("hidden"); return; }
    el.classList.remove("hidden"); el.classList.toggle("hungry", !!f.starving);
    const net = Math.round(f.net), sign = net > 0 ? "+" : "";
    let line;
    if (f.starving) line = `<div class="f-warn">⚠️ الغذاء خلص! الجيش والسكان جوعانين — الضرايب نازلة ${f.tax_cut}% لين يرجع غذاء. طوّر المزارع 🌾</div>`;
    else if (f.left != null) line = `<div class="f-warn">⏳ الأكل أكثر من الإنتاج — الغذاء يخلص بعد ${clock(f.left)}</div>`;
    else line = `<div class="muted small">✅ المزارع تكفي الجيش والسكان</div>`;
    el.innerHTML = `<div class="f-head"><span>🌾 الغذاء بالساعة</span><span class="f-net ${net < 0 ? "neg" : "pos"}">${sign}${fmt(net)}</span></div>` +
      `<div class="muted small">🌾 إنتاج +${fmt(Math.round(f.made))} • ⚔️ الجيش ياكل ${fmt(Math.round(f.army))} • 👥 السكان ياكلون ${fmt(Math.round(f.people))}</div>` + line;
  }
  function setView(view) {
    S.view = view;
    $("view-kingdom").classList.toggle("hidden", view !== "kingdom");
    $("view-map").classList.toggle("hidden", view !== "map");
    $("view-shop").classList.toggle("hidden", view !== "shop");
    for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.dataset.view === view);
    if (view === "map") openWorld();
    if (view === "shop") renderShop();
    tip(view);
  }
  async function openWorld() {
    if (!worldMap) {
      worldMap = new WorldMap($("world-map"), {
        maxZoom: 140, active: () => S.view === "map",
        onTap: (x, y, k) => {
          if (!k) return;
          haptic();
          if (k.id === S.k.id && worldMap.cam.s < CITY_S) return worldMap.flyTo(k.x, k.y, CITY_ZOOM);   // ادخل مدينتك
          info(k.id);
        },
        onBuilding: (kind) => { haptic(); openBuilding(kind); },          // اضغط أي مبنى بالمدينة ← نافذته (تطوير/تدريب)
      });
      for (const b of document.querySelectorAll("#view-map .tool[data-zoom]")) b.onclick = () => worldMap.zoom(b.dataset.zoom > 0 ? 1.4 : 1 / 1.4);
      $("map-home").onclick = () => worldMap.flyTo(S.k.x, S.k.y, worldMap.cam.s >= CITY_S ? 16 : CITY_ZOOM);   // دخول/طلوع من المدينة
      $("map-legend-btn").onclick = () => $("map-legend").classList.toggle("hidden");
      $("map-legend").innerHTML = Object.entries(S.cat.terrain).map(([key, name]) => `<span><i style="background:${TILE[key]}"></i>${esc(name)}</span>`).join("") +
        `<span><i style="background:${S.k.color}"></i>أراضي الممالك (تكبر من القلعة 5)</span>` +
        `<span class="wide">🏰 القلعة تكبر مع مستواها: ${STAGE_NAME.slice(1).map((n, i) => `${n} (${[1, 3, 6, 10, 15][i]}+)`).join("، ")}</span>` +
        `<span class="wide">🛡️ = محمية الحين (مبتدئ أو درع)</span>`;
    }
    try { S.map = await api("map"); } catch (e) { if (!S.map) return toast(reason(e.message)); }
    worldMap.setData(S.map); worldMap.resize();
    if (!openWorld.centered) { worldMap.center(S.k.x, S.k.y, CITY_ZOOM); openWorld.centered = true; }   // تبدأ داخل مدينتك
  }
  /* ═══════════ المباني: كل مبنى ينضغط ويفتح نافذته (المستوى، الوظيفة، الإنتاج، التطوير) ═══════════ */
  const levelOf = (kind) => ((S.k.buildings.find((b) => b.kind === kind) || {}).level || 0);
  const queued = (kind) => (S.k.queue || []).find((q) => q.kind === kind);
  const nowSec = () => (Date.now() + (S.skew || 0)) / 1000;
  function clock(sec) {
    sec = Math.max(0, Math.ceil(sec));
    const d = Math.floor(sec / 86400), h = Math.floor(sec / 3600) % 24, m = Math.floor(sec / 60) % 60, s2 = sec % 60;
    if (d) return `${d}ي ${h}س`;
    if (h) return `${h}س ${m}د`;
    return m ? `${m}د ${s2}ث` : `${s2}ث`;
  }
  const resName = (key) => { const r = S.cat.resources.find((x) => x.key === key) || { emoji: "", name: key }; return `${r.emoji} ${esc(r.name)}`; };
  function why(e) {                                     // رسالة الرفض الواضحة (مع التفاصيل من السيرفر)
    const d = e.data || {};
    if (e.message === "need_castle" && d.level) return `🏰 تحتاج القلعة مستوى ${d.level} أول`;
    if (e.message === "no_resources" && d.missing) return "💰 ناقصك: " + Object.entries(d.missing).map(([r, n]) => `${resName(r)} ${fmt(n)}`).join("، ");
    if (e.message === "need_barracks" && d.level) return `⚔️ تحتاج الثكنات مستوى ${d.level} أول`;
    if (e.message === "batch_too_big" && d.max) return `⚔️ أكبر دفعة الحين ${fmt(d.max)} (طوّر الثكنات تكبر)`;
    if (d.until && ["shop_limit", "shop_cooldown", "boost_active"].includes(e.message)) {
      const left = clock(d.until - nowSec());
      if (e.message === "shop_limit") return `🛒 خلص حدّك اليومي — يرجع بعد ${left}`;
      if (e.message === "shop_cooldown") return `⏳ تقدر تشتريه مرة ثانية بعد ${left}`;
      return `⏳ عندك تعزيز شغال من نفس النوع — يخلص بعد ${left}`;
    }
    if (e.message === "storage_full" && d.resource) return `📦 مخزن ${resName(d.resource)} ما يكفي — طوّر الخزينة أو اصرف منه`;
    if (d.until && ["attack_cooldown", "attack_limit", "target_shielded"].includes(e.message)) {
      const left = clock(d.until - nowSec());
      if (e.message === "attack_cooldown") return `⏳ جيشك يرتاح — تقدر تهاجم بعد ${left} (دفاعك شغال عادي)`;
      if (e.message === "attack_limit") return `🔁 هاجمتها ${S.cat.rules.attacks_per_target} مرات اليوم — ترجع تقدر بعد ${left}`;
      if (e.message === "target_shielded") return `🛡️ عليها درع بعد خسارة كبيرة — ينتهي بعد ${left}`;
      return reason(e.message);
    }
    if (e.message === "not_enough_units" && d.missing) return "⚔️ ناقصك جنود: " + Object.entries(d.missing).map(([u, n]) => `${unitName(u)} ${fmt(n)}`).join("، ");
    return reason(e.message);
  }
  function renderBuildings() {
    const k = S.k, castle = levelOf("castle");
    $("buildings").innerHTML = S.cat.buildings.map((m) => {
      const lvl = levelOf(m.key), q = queued(m.key);
      let tag = lvl ? `المستوى ${lvl}` : "غير مبني";
      if (!lvl && castle < m.castle) tag = `🔒 قلعة ${m.castle}`;
      const busy = q ? `<div class="b-q small" data-finish="${q.finish}">⏳ ${lvl ? "تطوير" : "بناء"} → ${q.target} • ${clock(q.finish - nowSec())}</div>` : "";
      return `<div class="bld tap${lvl ? "" : " off"}" role="button" tabindex="0" data-kind="${m.key}"><div class="b-e">${m.emoji}</div>` +
        `<div><b>${esc(m.name)}</b><span class="lvl">${tag}</span><div class="muted small">${esc(m.desc)}</div>${busy}</div></div>`;
    }).join("");
    if (k.queue && k.queue.length) S.nextFinish = Math.min(...k.queue.map((q) => q.finish));
    else S.nextFinish = null;
  }
  function tickBuilds() {
    for (const el of document.querySelectorAll("[data-finish]")) {
      const left = Number(el.dataset.finish) - nowSec();
      el.textContent = el.textContent.replace(/• .*$/, "• " + (left > 0 ? clock(left) : "يخلص الحين…"));
    }
    const due = (S.nextFinish && nowSec() >= S.nextFinish + 1) || (S.foodEnd && nowSec() >= S.foodEnd + 1) ||
      (S.nextTrain && nowSec() >= S.nextTrain + 1);
    if (due && !tickBuilds.busy) {                       // خلص تطوير أو تدريب أو الغذاء ← آخر حالة من السيرفر
      tickBuilds.busy = true; S.nextFinish = null; S.foodEnd = null; S.nextTrain = null;
      refresh().finally(() => { tickBuilds.busy = false; });
    }
  }
  async function refresh() {
    try {
      const me = await api("me");
      if (me.kingdom) { S.k = me.kingdom; S.skew = me.now * 1000 - Date.now(); renderKingdom(); loadReports(); }
      if (S.open && !$("sheet").classList.contains("hidden")) openBuilding(S.open, true);
    } catch (e) { /* */ }
  }
  const perHour = (out) => {
    const rows = Object.entries(out || {}).filter(([, v]) => v > 0);
    return rows.length ? rows.map(([r, v]) => `${resName(r)} +${fmt(Math.round(v))}/ساعة`).join("<br>") : "";
  };
  const refundText = (refund) => Object.entries(refund || {}).map(([r, v]) => `${resName(r)} ${fmt(v)}`).join("، ") || "ولا شي";
  function buildingSheet(b, confirm, cancelAsk) {
    const m = S.cat.buildings.find((x) => x.key === b.kind), n = b.next, have = S.k.resources;
    let h = `<div class="info-head"><div class="info-emb" style="background:var(--bg)">${m.emoji}</div>` +
      `<div><h2 style="margin:0">${esc(m.name)}</h2><div class="muted">${b.level ? `⭐ المستوى ${b.level} من ${b.max}` : "غير مبني بعد"}</div></div></div>` +
      `<p class="small" style="margin:6px 0 10px">🛠️ ${esc(b.role)}</p><div class="info-rows">`;
    const prod = perHour(b.output);
    h += `<div class="card"><div class="stat-k">📦 الإنتاج الحين</div><b class="small">${prod || (b.level ? "ما ينتج موارد" : "—")}</b></div>`;
    if (b.population != null) h += `<div class="card"><div class="stat-k">👥 السكان</div><b>${fmt(b.population)}</b></div>`;
    if (b.eats != null) h += `<div class="card"><div class="stat-k">🌾 ياكلون بالساعة</div><b>${fmt(Math.round(b.eats))}</b></div>`;
    if (b.storage != null) h += `<div class="card"><div class="stat-k">🗄️ المخزن لكل مورد</div><b>${fmt(b.storage)}</b></div>`;
    if (b.cap != null) h += `<div class="card"><div class="stat-k">📏 أعلى مستوى للمباني</div><b>${b.cap}</b></div>`;
    if (b.effect) h += `<div class="card"><div class="stat-k">✨ ${esc(b.effect.label)}</div><b>${fmt(b.effect.value)}</b></div>`;
    h += `</div>`;
    const eff = b.effect || (n && n.effect);
    if (eff && !eff.active) h += `<p class="muted small">ℹ️ أثر هذا المبنى يشتغل لما ينفتح قسم «${esc(eff.later)}»، وتطويره من الحين محفوظ لك.</p>`;
    else if (eff) h += `<p class="muted small">✅ أثر هذا المبنى شغال بقسم «${esc(eff.later)}».</p>`;
    if (b.building) {
      h += `<div class="card" style="margin-bottom:10px">⏳ ${b.level ? "يتطوّر" : "ينبني"} للمستوى ${b.building.target} — يخلص بعد ` +
        `<b data-finish="${b.building.finish}">• ${clock(b.building.finish - nowSec())}</b></div>`;
      if (cancelAsk) {
        h += `<div class="card refund"><b>متأكد تلغي؟</b> يرجع لك ${S.cat.rules.refund_pct}% بس: ${refundText(b.building.refund)}` +
          `<div class="muted small">والباقي يضيع، والمبنى يبقى بالمستوى ${b.level}.</div></div>` +
          `<div class="b-actions"><button id="c-back" class="btn ghost">رجوع</button><button id="c-confirm" class="btn danger">✖ تأكيد الإلغاء</button></div>`;
      } else {
        h += `<button id="b-stop" class="btn danger wide">✖ إلغاء ${b.level ? "التطوير" : "البناء"} (يرجع ${S.cat.rules.refund_pct}%)</button>`;
      }
    }
    if (n) {
      h += `<h3 style="margin:8px 0 6px">${b.level ? `⬆️ المستوى ${n.level}` : "🔨 البناء"} — التكلفة</h3><div class="cost">` +
        Object.entries(n.cost).map(([r, need]) => { const ok = (have[r] || 0) >= need;
          return `<div class="c-row ${ok ? "ok" : "no"}"><span>${resName(r)}</span><b>${fmt(need)}</b><span class="small">${ok ? "✅" : `❌ عندك ${fmt(have[r] || 0)}`}</span></div>`; }).join("") +
        `<div class="c-row"><span>⏱️ الوقت</span><b>${clock(n.seconds)}</b><span></span></div></div>`;
      const after = [];
      const np = perHour(n.output); if (np) after.push(`📦 ${np}`);
      if (n.population != null) after.push(`👥 السكان ${fmt(n.population)}` + (n.eats != null ? ` (ياكلون 🌾 ${fmt(Math.round(n.eats))}/ساعة)` : ""));
      if (n.storage != null) after.push(`🗄️ المخزن ${fmt(n.storage)}`);
      if (n.cap != null) after.push(`📏 المباني لين المستوى ${n.cap}`);
      if (n.unlocks && n.unlocks.length) after.push("🔓 يفتح: " + n.unlocks.map((u) => esc(S.cat.buildings.find((x) => x.key === u).name)).join("، "));
      if (after.length) h += `<p class="small muted" style="margin:8px 0">بعد التطوير:<br>${after.join("<br>")}</p>`;
    } else h += `<p class="small">🌟 وصل لأعلى مستوى</p>`;
    if (b.can_upgrade && confirm) {
      h += `<div class="card confirm"><b>متأكد؟</b> بينخصم ${Object.entries(n.cost).map(([r, v]) => `${resName(r)} ${fmt(v)}`).join("، ")}</div>` +
        `<div class="b-actions"><button id="b-cancel" class="btn ghost">رجوع</button><button id="b-confirm" class="btn">✅ تأكيد الترقية</button></div>`;
    } else if (b.can_upgrade) {
      h += `<button id="b-up" class="btn wide">${b.level ? `⬆️ تطوير للمستوى ${n.level}` : "🔨 بناء"}</button>`;
    } else if (b.problem) {
      h += `<div class="b-no" id="b-why">${why({ message: b.problem.reason, data: b.problem })}</div>` +
        `<button class="btn wide" disabled>${b.level ? "⬆️ تطوير" : "🔨 بناء"}</button>`;
    }
    return h;
  }
  async function openBuilding(kind, quiet) {
    S.open = kind;
    let res;
    try { res = await api("building", { kind }); } catch (e) { if (!quiet) toast("❌ " + why(e)); return; }
    S.k = res.kingdom; renderKingdom(); showBuilding(res.building, false);
    if (!quiet) $("sheet").classList.remove("hidden");
  }
  function showBuilding(b, confirm, cancelAsk) {
    $("sheet-body").innerHTML = buildingSheet(b, confirm, cancelAsk);
    const up = $("b-up"), ok = $("b-confirm"), back = $("b-cancel");
    if (up) up.onclick = () => { haptic(); showBuilding(b, true); };
    if (back) back.onclick = () => showBuilding(b, false);
    if (ok) ok.onclick = () => upgrade(b, ok);
    const stop = $("b-stop"), cback = $("c-back"), cok = $("c-confirm");
    if (stop) stop.onclick = () => { haptic(); showBuilding(b, false, true); };
    if (cback) cback.onclick = () => showBuilding(b, false);
    if (cok) cok.onclick = () => cancelBuild(b, cok);
  }
  async function cancelBuild(b, btn) {                  // المرحلة 2.2: الإلغاء — السيرفر يحسب المرتجع من اللي انصرف فعلاً
    btn.disabled = true;
    const id = S.pendingCancel && S.pendingCancel.kind === b.kind ? S.pendingCancel.rid : rid();
    S.pendingCancel = { kind: b.kind, rid: id };
    try {
      const res = await api("cancel", { rid: id, kind: b.kind });
      S.pendingCancel = null; haptic("heavy");
      S.k = res.kingdom; renderKingdom(); showBuilding(res.building, false);
      toast(`✖ انلغى — رجع لك: ${refundText(res.cancelled.refund)}`);
    } catch (e) {
      if (e.message !== "network") S.pendingCancel = null;
      toast("❌ " + why(e));
      openBuilding(b.kind, true);
    }
  }
  async function upgrade(b, btn) {
    btn.disabled = true;
    const id = S.pending && S.pending.kind === b.kind ? S.pending.rid : rid();   // نفس الطلب لو انعاد ← ما ينخصم مرتين
    S.pending = { kind: b.kind, rid: id };
    try {
      const res = await api("upgrade", { rid: id, kind: b.kind });
      S.pending = null; haptic("heavy");
      S.k = res.kingdom; renderKingdom(); showBuilding(res.building, false);
      toast(`✅ بدأ ${b.level ? "التطوير" : "البناء"} — يخلص بعد ${clock(res.started.finish - nowSec())}`);
    } catch (e) {
      if (e.message !== "network") S.pending = null;
      toast("❌ " + why(e));
      openBuilding(b.kind, true);
    }
  }
  $("buildings").onclick = (e) => { const el = e.target.closest(".bld[data-kind]"); if (el) { haptic(); openBuilding(el.dataset.kind); } };
  $("buildings").onkeydown = (e) => { const el = e.target.closest(".bld[data-kind]"); if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openBuilding(el.dataset.kind); } };

  /* ═══════════ المرحلة 3: الجيش (التدريب) والمعارك ═══════════ */
  const unitMeta = (key) => S.cat.units.find((u) => u.key === key) || { emoji: "", name: key, cost: {} };
  const unitName = (key) => { const u = unitMeta(key); return `${u.emoji} ${esc(u.name)}`; };
  const countOf = (key) => ((S.k.units.find((u) => u.kind === key) || {}).count || 0);
  const unitsText = (map) => Object.entries(map || {}).filter(([, n]) => n > 0).map(([u, n]) => `${unitName(u)} ${fmt(n)}`).join("، ") || "ولا أحد";
  function renderArmy() {
    const k = S.k, barracks = levelOf("barracks");
    $("army-sub").textContent = barracks ? `⚔️ الثكنات مستوى ${barracks} • أكبر دفعة ${fmt(k.batch_max)} • أسرع ${k.train_speed}%` :
      "🔒 ابنِ الثكنات (من القلعة 2) عشان تدرّب جنود";
    $("training").innerHTML = (k.training || []).map((t, i) =>
      `<div class="t-row" data-train="${t.id}"><span>⏳ ${unitName(t.kind)} × ${fmt(t.count)}<span class="muted small" data-finish="${t.finish}"> • ${clock(t.finish - nowSec())}</span>` +
      `${i && t.started > nowSec() ? `<span class="muted small"> (بالطابور)</span>` : ""}</span>` +
      `<button class="btn danger" data-cancel-train="${t.id}">✖</button></div>`).join("");
    $("units").innerHTML = S.cat.units.map((u) => {
      const n = countOf(u.key), locked = barracks < u.barracks;
      return `<div class="unit tap${locked && !n ? " off" : ""}" role="button" tabindex="0" data-unit="${u.key}"><span>${u.emoji} ${esc(u.name)}` +
        `<span class="u-stats">⚔️ ${u.atk} • 🛡️ ${u.def} • 🌾 ياكلون ${fmt(Math.round(u.food * n))}/س${locked ? ` • 🔒 ثكنات ${u.barracks}` : ""}</span></span><b>${fmt(n)}</b></div>`;
    }).join("");
    if (k.training && k.training.length) S.nextTrain = Math.min(...k.training.map((t) => t.finish)); else S.nextTrain = null;
  }
  function trainMax(u) {                              // أكبر عدد تقدر تدرّبه الحين (الموارد + طاقة الثكنات) — للعرض بس
    let n = S.k.batch_max || 0;
    for (const [r, c] of Object.entries(u.cost)) n = Math.min(n, Math.floor((S.k.resources[r] || 0) / c));
    return Math.max(0, n);
  }
  function unitSheet(key, count, confirm) {
    const u = unitMeta(key), have = S.k.resources, barracks = levelOf("barracks");
    const secs = Math.max(1, Math.ceil(u.time * count * (1 - (S.k.train_speed || 0) / 100)));
    let h = `<div class="info-head"><div class="info-emb" style="background:var(--bg)">${u.emoji}</div><div><h2 style="margin:0">${esc(u.name)}</h2>` +
      `<div class="muted">عندك ${fmt(countOf(key))}</div></div></div><div class="info-rows">` +
      `<div class="card"><div class="stat-k">⚔️ الهجوم</div><b>${u.atk}</b></div><div class="card"><div class="stat-k">🛡️ الدفاع</div><b>${u.def}</b></div>` +
      `<div class="card"><div class="stat-k">🌾 ياكل بالساعة</div><b>${u.food}</b></div><div class="card"><div class="stat-k">🎒 يشيل غنايم</div><b>${u.carry}</b></div>` +
      `<div class="card"><div class="stat-k">💪 يتفوّق على</div><b>${u.strong ? unitName(u.strong) : "—"}</b></div>` +
      `<div class="card"><div class="stat-k">🏹 يطلع بهجوم؟</div><b>${u.attack ? "نعم" : "لا (دفاع بس)"}</b></div></div>`;
    if (barracks < u.barracks) return h + `<div class="b-no" id="u-why">⚔️ تحتاج الثكنات مستوى ${u.barracks} أول</div>`;
    if ((S.k.training || []).length >= S.k.train_queue) return h + `<div class="b-no" id="u-why">${reason("train_queue_full")}</div>`;
    if (S.k.food && S.k.food.starving) return h + `<div class="b-no" id="u-why">${reason("hungry")}</div>`;
    h += `<h3 style="margin:8px 0 6px">🏋️ تدريب</h3><div class="counter"><button class="btn ghost" id="u-minus">−</button>` +
      `<input id="u-count" class="input" type="number" inputmode="numeric" min="1" max="${S.k.batch_max}" value="${count}">` +
      `<button class="btn ghost" id="u-plus">＋</button><button class="btn ghost" id="u-max">الأقصى</button></div><div class="cost">` +
      Object.entries(u.cost).map(([r, c]) => { const need = c * count, ok = (have[r] || 0) >= need;
        return `<div class="c-row ${ok ? "ok" : "no"}"><span>${resName(r)}</span><b>${fmt(need)}</b><span class="small">${ok ? "✅" : `❌ عندك ${fmt(have[r] || 0)}`}</span></div>`; }).join("") +
      `<div class="c-row"><span>⏱️ الوقت</span><b>${clock(secs)}</b><span></span></div></div>`;
    if (confirm) {
      h += `<div class="card confirm"><b>متأكد؟</b> تدريب ${fmt(count)} ${esc(u.name)} — بينخصم ${Object.entries(u.cost).map(([r, c]) => `${resName(r)} ${fmt(c * count)}`).join("، ")}</div>` +
        `<div class="b-actions"><button id="u-back" class="btn ghost">رجوع</button><button id="u-confirm" class="btn">✅ تأكيد التدريب</button></div>`;
    } else h += `<button id="u-train" class="btn wide"${count >= 1 && count <= trainMax(u) ? "" : " disabled"}>🏋️ درّب ${fmt(count)}</button>`;
    return h;
  }
  function showUnit(key, count, confirm) {
    S.unitCount = count;
    $("sheet-body").innerHTML = unitSheet(key, count, confirm);
    const u = unitMeta(key), set = (n) => showUnit(key, Math.max(1, Math.min(S.k.batch_max || 1, n || 1)), false);
    const input = $("u-count");
    if (input) input.onchange = () => set(parseInt(input.value, 10));
    if ($("u-minus")) $("u-minus").onclick = () => set(count - 1);
    if ($("u-plus")) $("u-plus").onclick = () => set(count + 1);
    if ($("u-max")) $("u-max").onclick = () => set(trainMax(u));
    if ($("u-train")) $("u-train").onclick = () => { haptic(); showUnit(key, count, true); };
    if ($("u-back")) $("u-back").onclick = () => showUnit(key, count, false);
    if ($("u-confirm")) $("u-confirm").onclick = () => trainUnits(key, count, $("u-confirm"));
  }
  function openUnit(key) {
    S.open = null; showUnit(key, Math.max(1, Math.min(10, trainMax(unitMeta(key)) || 1)), false);
    $("sheet").classList.remove("hidden"); tip("army");
  }
  async function trainUnits(key, count, btn) {
    btn.disabled = true;
    const id = S.pendingTrain && S.pendingTrain.key === `${key}:${count}` ? S.pendingTrain.rid : rid();
    S.pendingTrain = { key: `${key}:${count}`, rid: id };
    try {
      const res = await api("train", { rid: id, kind: key, count });
      S.pendingTrain = null; haptic("heavy"); S.k = res.kingdom; renderKingdom(); showUnit(key, count, false);
      toast(`✅ بدأ تدريب ${fmt(count)} ${unitMeta(key).name} — يخلص بعد ${clock(res.started.finish - nowSec())}`);
    } catch (e) {
      if (e.message !== "network") S.pendingTrain = null;
      toast("❌ " + why(e)); await refresh(); showUnit(key, count, false);
    }
  }
  function askCancelTrain(batchId) {
    const t = (S.k.training || []).find((x) => x.id === batchId); if (!t) return;
    S.open = null;
    $("sheet-body").innerHTML = `<h2>✖ إلغاء التدريب</h2><div class="card refund"><b>متأكد تلغي؟</b> ${unitName(t.kind)} × ${fmt(t.count)} — ` +
      `يرجع لك ${S.cat.rules.refund_pct}% بس: ${refundText(t.refund)}</div>` +
      `<div class="b-actions"><button id="ct-back" class="btn ghost">رجوع</button><button id="ct-confirm" class="btn danger">✖ تأكيد الإلغاء</button></div>`;
    $("sheet").classList.remove("hidden");
    $("ct-back").onclick = () => $("sheet").classList.add("hidden");
    $("ct-confirm").onclick = async () => {
      const btn = $("ct-confirm"); btn.disabled = true;
      try {
        const res = await api("cancel_train", { rid: rid(), id: batchId });
        haptic("heavy"); S.k = res.kingdom; renderKingdom(); $("sheet").classList.add("hidden");
        toast(`✖ انلغى التدريب — رجع لك: ${refundText(res.cancelled.refund)}`);
      } catch (e) { toast("❌ " + why(e)); $("sheet").classList.add("hidden"); refresh(); }
    };
  }
  $("units").onclick = (e) => { const el = e.target.closest(".unit[data-unit]"); if (el) { haptic(); openUnit(el.dataset.unit); } };
  $("units").onkeydown = (e) => { const el = e.target.closest(".unit[data-unit]"); if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openUnit(el.dataset.unit); } };
  $("training").onclick = (e) => { const b = e.target.closest("[data-cancel-train]"); if (b) { haptic(); askCancelTrain(Number(b.dataset.cancelTrain)); } };

  /* المعارك: الهجوم من نافذة المملكة بالخريطة، والتقرير من السيرفر */
  function attackSheet(k, picks) {
    const list = S.cat.units.filter((u) => u.attack && countOf(u.key) > 0);
    let h = `<h2>⚔️ هجوم على ${esc(k.emblem)} ${esc(k.name)}</h2><p class="muted small">⚡ قوته العامة ${fmt(k.power)} — اختار مين يطلع (المدافعين يبقون للدفاع).</p>`;
    if (!list.length) return h + `<div class="b-no" id="a-why">ما عندك جنود يطلعون بهجوم — درّب من قسم الجيش</div>`;
    h += list.map((u) => `<div class="atk-row"><span>${u.emoji} ${esc(u.name)} <span class="muted small">(عندك ${fmt(countOf(u.key))})</span></span>` +
      `<input class="input" type="number" inputmode="numeric" min="0" max="${countOf(u.key)}" value="${picks[u.key] || 0}" data-pick="${u.key}">` +
      `<button class="btn ghost" data-all="${u.key}">الكل</button></div>`).join("");
    const raw = list.reduce((sum, u) => sum + (picks[u.key] || 0) * u.atk, 0);
    h += `<p class="small">⚔️ هجومك قبل التفوّق والحظ: <b>${fmt(raw)}</b></p>` +
      `<div class="warn">⚠️ المعركة لحظية من السيرفر: الفايز يخسر 5–15% من جنوده والخسران 20–35%. لو فزت تنهب لين ${S.cat.rules.loot_pct}% من مواردهم غير المحمية (بحد اللي يشيله جيشك، وأقل لو انتهبت كثير اليوم).` +
      `<br>⏳ بعدها تنتظر ${clock(S.cat.rules.attack_cooldown)} قبل هجومك الجاي — ودفاعك يبقى شغال.` +
      (k.attack && k.attack.ends_protection ? `<br>🛡️ <b>انتبه:</b> حماية المبتدئ حقتك بتنتهي لو هاجمت.` : "") +
      (k.attack && k.attack.ends_shield ? `<br>🛡️ <b>انتبه:</b> درعك بينشال لو هاجمت.` : "") + `</div>` +
      `<div class="b-actions"><button id="a-back" class="btn ghost">رجوع</button><button id="a-go" class="btn"${raw > 0 ? "" : " disabled"}>⚔️ هجوم!</button></div>`;
    return h;
  }
  function showAttack(k, picks) {
    $("sheet-body").innerHTML = attackSheet(k, picks);
    for (const input of document.querySelectorAll("#sheet-body [data-pick]")) {
      input.onchange = () => { const key = input.dataset.pick; picks[key] = Math.max(0, Math.min(countOf(key), parseInt(input.value, 10) || 0)); showAttack(k, picks); };
    }
    for (const b of document.querySelectorAll("#sheet-body [data-all]")) b.onclick = () => { picks[b.dataset.all] = countOf(b.dataset.all); showAttack(k, picks); };
    if ($("a-back")) $("a-back").onclick = () => info(k.id);
    if ($("a-go")) $("a-go").onclick = () => attack(k, picks, $("a-go"));
  }
  async function attack(k, picks, btn) {
    btn.disabled = true;
    const units = Object.fromEntries(Object.entries(picks).filter(([, n]) => n > 0));
    const sig = JSON.stringify([k.id, units]);
    const id = S.pendingAttack && S.pendingAttack.sig === sig ? S.pendingAttack.rid : rid();
    S.pendingAttack = { sig, rid: id };
    try {
      const res = await api("attack", { rid: id, target: k.id, units });
      S.pendingAttack = null; haptic("heavy"); S.k = res.kingdom; renderKingdom(); showReport(res.report);
      toast(res.report.won ? "🏆 فزت بالمعركة!" : "💔 خسرت المعركة");
      loadReports();
    } catch (e) {
      if (e.message !== "network") S.pendingAttack = null;
      toast("❌ " + why(e)); await refresh(); info(k.id);
    }
  }
  function reportHTML(r) {
    const att = r.attacker, def = r.defender, mine = r.mine === "attack";
    const top = Math.max(att.power, def.power, 1), luck = Math.round(((r.luck || 1) - 1) * 100);
    return `<p class="muted small" style="text-align:center;margin:0">${mine ? `⚔️ هجومك على ${esc(def.emblem)} ${esc(def.name)}` : `🛡️ ${esc(att.emblem)} ${esc(att.name)} هاجمك`}</p>` +
      `<div class="bars"><div class="bar att"><i style="width:${Math.round(att.power / top * 100)}%"></i><span>⚔️ ${esc(att.name)} — قوة الهجوم ${fmt(Math.round(att.power))}</span></div>` +
      `<div class="bar def"><i style="width:${Math.round(def.power / top * 100)}%"></i><span>🛡️ ${esc(def.name)} — قوة الدفاع ${fmt(Math.round(def.power))}</span></div></div>` +
      `<div class="result ${r.won ? "won" : "lost"}">${r.won ? "🏆 فزت" : "💔 خسرت"}</div>` +
      `<p class="muted small" style="text-align:center;margin:0 0 6px">🎲 حظ المعركة ${luck > 0 ? "+" : ""}${luck}%</p>` +
      ["attack", "defense"].filter((slot) => r.boosts && r.boosts[slot]).map((slot) => {
        const it = S.cat.shop.find((x) => x.key === r.boosts[slot]) || { emoji: "✨", name: r.boosts[slot] };
        return `<p class="muted small" style="text-align:center;margin:0 0 6px">🛒 ${slot === "attack" ? "المهاجم" : "المدافع"} استخدم ${it.emoji} ${esc(it.name)}</p>`;
      }).join("") +
      `<div class="card" style="margin-bottom:6px"><div class="stat-k">⚔️ طلع للهجوم</div><b class="small">${unitsText(att.sent)}</b></div>` +
      `<div class="card" style="margin-bottom:6px"><div class="stat-k">💀 خسائر المهاجم</div><b class="small">${unitsText(att.lost)}</b></div>` +
      `<div class="card" style="margin-bottom:6px"><div class="stat-k">💀 خسائر المدافع</div><b class="small">${unitsText(def.lost)}</b></div>` +
      `<div class="card" style="margin-bottom:6px"><div class="stat-k">💰 الغنايم</div><b class="small">${refundText(r.loot)}</b></div>` +
      (r.loot_pct != null && r.win ? `<p class="muted small">💰 نسبة النهب بهالمعركة ${r.loot_pct}%${r.loot_pct < S.cat.rules.loot_pct ? " (أقل لأن المملكة انتهبت اليوم)" : ""}</p>` : "") +
      (r.shield ? `<p class="muted small">🛡️ المدافع أخذ درع ${S.cat.rules.shield_hours} ساعة بعد الخسارة الكبيرة (ينشال لو هاجم)</p>` : "") +
      (r.ended_protection ? `<p class="muted small">⚠️ انتهت حماية المبتدئ حق المهاجم لأنه هاجم</p>` : "") +
      (r.ended_shield ? `<p class="muted small">⚠️ انشال درع المهاجم لأنه هاجم</p>` : "") +
      (mine && r.next_attack ? `<p class="muted small">⏳ هجومك الجاي بعد ${clock(r.next_attack - nowSec())} — ودفاعك شغال طول الوقت</p>` : "") +
      `<button id="r-enemy" class="btn ghost wide">${mine ? "🔎" : "⚔️ رد الهجوم —"} ${esc(mine ? def.emblem : att.emblem)} ${esc(mine ? def.name : att.name)}</button>`;
  }
  function showReport(r) {
    S.open = null; $("sheet-body").innerHTML = reportHTML(r); $("sheet").classList.remove("hidden");
    $("r-enemy").onclick = () => { haptic(); info(r.mine === "attack" ? r.defender.id : r.attacker.id); };
  }
  async function loadReports() {
    try {
      const { reports } = await api("reports"); S.reports = reports;
      $("reports").innerHTML = reports.length ? reports.map((r, i) => {
        const other = r.mine === "attack" ? r.defender : r.attacker;
        return `<div class="rep ${r.won ? "won" : "lost"}" data-rep="${i}"><div class="r-i">${r.mine === "attack" ? "⚔️" : "🛡️"}</div><div><b>${r.won ? "فزت" : "خسرت"} — ` +
          `${r.mine === "attack" ? "هجمت على" : "هاجمك"} ${esc(other.emblem)} ${esc(other.name)}</b><div class="muted small">${clock(nowSec() - r.at)} مضت • 💰 ${refundText(r.loot)}</div></div></div>`;
      }).join("") : `<div class="muted small">ما فيه معارك للحين</div>`;
    } catch (e) { /* */ }
  }
  $("reports").onclick = (e) => { const el = e.target.closest("[data-rep]"); if (el && S.reports) showReport(S.reports[Number(el.dataset.rep)]); };

  function compareArmy(theirs) {                     // تقدير بس (أنواع جنودهم ما تنكشف)
    const mine = S.cat.units.reduce((sum, u) => sum + countOf(u.key) * (u.power || 0), 0);
    if (!theirs && !mine) return "متساوين";
    const r = theirs / Math.max(1, mine);
    return r > 1.5 ? "🔴 أقوى منك بكثير" : r > 1.1 ? "🟠 أقوى منك" : r >= 0.9 ? "🟡 قريب منك" : r >= 0.5 ? "🟢 أضعف منك" : "🟢 أضعف منك بكثير";
  }
  async function info(id) {
    S.open = null;
    try {
      const { info: k } = await api("info", { id }); const f = factionOf(k.faction);
      $("sheet-body").innerHTML = `<div class="info-head"><div class="info-emb" style="background:${esc(k.color)}">${esc(k.emblem)}</div>` +
        `<div><h2 style="margin:0">${esc(k.name)}</h2><div class="muted">👤 ${esc(k.owner)}</div></div></div>` +
        `<div class="info-castle" id="i-castle">${castleSVG(k.color, k.emblem, k.level)}<div class="muted small">🏰 ${STAGE_NAME[castleStage(k.level)]} — القلعة مستوى ${k.castle || k.level}</div></div>` +
        `<div class="info-rows"><div class="card"><div class="stat-k">⚔️ الفصيل</div><b>${esc(f.emblem)} ${esc(f.name)}</b></div>` +
        `<div class="card"><div class="stat-k">⭐ المستوى</div><b>${k.level}</b></div>` +
        `<div class="card"><div class="stat-k">🏙️ المدن</div><b>${k.cities}</b></div>` +
        `<div class="card"><div class="stat-k">⚡ القوة العامة</div><b>${fmt(k.power)}</b></div>` +
        `<div class="card"><div class="stat-k">⚔️ قوة الجيش</div><b id="i-army">${fmt(k.army_power)}</b></div>` +
        `<div class="card"><div class="stat-k">🏗️ قوة المباني</div><b>${fmt(k.building_power)}</b></div>` +
        (S.k && k.id !== S.k.id ? `<div class="card"><div class="stat-k">📊 مقارنة بجيشك</div><b id="i-compare">${compareArmy(k.army_power)}</b></div>` : "") +
        `<div class="card"><div class="stat-k">🤝 التحالف</div><b>${k.alliance ? esc(k.alliance) : "بدون تحالف"}</b></div>` +
        `<div class="card"><div class="stat-k">📍 الموقع</div><b dir="ltr">(${k.x}, ${k.y})</b></div></div>` +
        (k.protected ? `<p class="muted small">🛡️ تحت حماية المبتدئ (72 ساعة من تأسيسها، وتنتهي لو هاجمت)</p>` : "") +
        (k.shielded ? `<p class="muted small">🛡️ عليها درع بعد خسارة كبيرة — ينتهي بعد ${clock(k.shield_until - nowSec())}</p>` : "") +
        (S.k && k.id === S.k.id ? `<p class="muted small">👑 هذي مملكتك</p>` : "") +
        (k.attack ? (k.attack.ok ? `<button id="i-attack" class="btn wide">⚔️ هجوم</button>` :
          `<div class="b-no" id="i-why">${why({ message: k.attack.reason, data: { until: k.attack.until } })}</div>`) : "");
      $("sheet").classList.remove("hidden");
      if ($("i-attack")) $("i-attack").onclick = () => { haptic(); showAttack(k, {}); };
    } catch (e) { toast(reason(e.message)); }
  }
  async function tip(section) {
    if (!TIPS[section] || S.seen.includes(section)) return;
    S.seen.push(section);
    $("tip-body").innerHTML = `<h2>${TIPS[section][0]}</h2><p>${TIPS[section][1]}</p>`;
    $("tip").classList.remove("hidden");
    $("tip-ok").onclick = () => { $("tip").classList.add("hidden"); api("seen", { rid: rid(), section }).catch(() => {}); };
  }

  /* ═══════════ البداية ═══════════ */
  async function boot() {
    show("boot"); $("boot-retry").classList.add("hidden"); $("boot-text").textContent = "⏳ جاري فتح بوابات المملكة…";
    if (!tg || !tg.initData) { $("boot-text").textContent = "افتح ZEENA KINGDOM من زر البوت بتلجرام 🏰"; return; }
    try {
      const [me, cat] = await Promise.all([api("me"), S.cat ? Promise.resolve(S.cat) : api("catalog")]);
      S.cat = cat; S.seen = me.seen || []; S.skew = me.now * 1000 - Date.now();
      if (me.kingdom) { S.k = me.kingdom; enterGame(); return; }
      $("welcome-prot").textContent = cat.rules.protection_hours;
      $("welcome-art").innerHTML = castleSVG("#e6b85c", "👑", 6);
      show("welcome");
    } catch (e) {
      $("boot-text").textContent = "❌ " + reason(e.message);
      if (!["auth", "banned"].includes(e.message)) $("boot-retry").classList.remove("hidden");
    }
  }
  $("boot-retry").onclick = boot;
  $("welcome-go").onclick = () => { show("create"); if (!buildCreate.done) { buildCreate(); buildCreate.done = true; } renderStep(); };
  for (const t of document.querySelectorAll(".tab")) t.onclick = () => { haptic(); setView(t.dataset.view); };
  $("sheet-close").onclick = () => { $("sheet").classList.add("hidden"); S.open = null; };
  $("sheet").onclick = (e) => { if (e.target.id === "sheet") $("sheet").classList.add("hidden"); };
  document.addEventListener("visibilitychange", async () => {   // رجع للعبة بعد ما طلع ← آخر حالة من السيرفر
    if (document.visibilityState === "visible" && S.k) {
      refresh();
    }
  });
  if (tg) { tg.ready(); tg.expand(); try { tg.setHeaderColor("#1c1712"); tg.setBackgroundColor("#120f0c"); } catch (e) { /* */ } }
  S.skew = 0;
  boot();
})();
