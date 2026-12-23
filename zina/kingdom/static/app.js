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
  };
  const TIPS = {
    kingdom: ["🏰 مملكتي", "هنا كل شي عن مملكتك: الموارد، المباني، الجيش، والقوة العامة.<br>" +
      "مملكتك محفوظة بالسيرفر وتكمل حتى وأنت طالع — ارجع متى ما بغيت تلقاها مثل ما تركتها.<br>" +
      "🛡️ الحماية تمنع أحد يهاجمك بأول أيامك."],
    map: ["🗺️ خريطة العالم", "اسحب بإصبعك للتنقل، وكبّر وصغّر بإصبعين أو بالأزرار.<br>" +
      "كل لون أرض مملكة، والقلعة عاصمتها — اضغطها تشوف معلوماتها العامة.<br>" +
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
    if (!data || !data.ok) throw new Error((data && data.reason) || "server");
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

  /* ═══════════ الخريطة ═══════════ */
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
      const before = this.toTile(px, py), s = Math.max(3, Math.min(44, this.cam.s * f));
      this.cam.s = s; const after = this.toTile(px, py);
      this.cam.x += before.x - after.x; this.cam.y += before.y - after.y; this.clamp(); this.draw();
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
      for (const k of m.kingdoms) {                     // أراضي الممالك وحدودها
        const r = k.r, px = ox + (k.x - r) * s, py = oy + (k.y - r) * s, size = (2 * r + 1) * s;
        if (px > W || py > H || px + size < 0 || py + size < 0) continue;
        ctx.fillStyle = k.c + "66"; ctx.fillRect(px, py, size, size);
        ctx.strokeStyle = k.c; ctx.lineWidth = Math.max(1.5, s / 8); ctx.strokeRect(px, py, size, size);
        const kx = ox + (k.x + 0.5) * s, ky = oy + (k.y + 0.5) * s, rad = Math.max(3, s * 0.48);
        ctx.beginPath(); ctx.arc(kx, ky, rad, 0, Math.PI * 2); ctx.fillStyle = k.c; ctx.fill();
        ctx.lineWidth = 2; ctx.strokeStyle = S.k && k.id === S.k.id ? "#fff" : "#1c1712"; ctx.stroke();
        if (s >= 10) { ctx.font = `${Math.floor(s * 0.6)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(k.e, kx, ky + 1); }
        if (s >= 16) {
          ctx.font = `bold ${Math.min(14, s * 0.45)}px sans-serif`; ctx.lineWidth = 3; ctx.strokeStyle = "#000a";
          ctx.strokeText(k.n, kx, ky + rad + 10); ctx.fillStyle = "#fff"; ctx.fillText(k.n, kx, ky + rad + 10);
        }
      }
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
    show("game"); renderKingdom(); setView(S.view);
    clearInterval(clockTimer); clockTimer = setInterval(renderShield, 1000);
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
    $("resources").innerHTML = S.cat.resources.map((r) =>
      `<div class="res"><div class="r-e">${r.emoji}</div><div class="r-v">${fmt(k.resources[r.key])}</div><div class="r-n">${esc(r.name)}</div></div>`).join("");
    $("st-power").textContent = fmt(k.power); $("st-cities").textContent = k.cities;
    $("st-spot").textContent = `(${k.x}, ${k.y})`; $("st-faction").textContent = `${f.emblem} ${f.name}`;
    const bmeta = Object.fromEntries(S.cat.buildings.map((b) => [b.key, b]));
    $("buildings").innerHTML = k.buildings.map((b) => { const m = bmeta[b.kind];
      return `<div class="bld"><div class="b-e">${m.emoji}</div><div><b>${esc(m.name)}</b><span class="lvl">المستوى ${b.level}</span>` +
        `<div class="muted small">${esc(m.desc)}</div></div></div>`; }).join("");
    const umeta = Object.fromEntries(S.cat.units.map((u) => [u.key, u]));
    $("units").innerHTML = k.units.map((u) => `<div class="unit"><span>${umeta[u.kind].emoji} ${esc(umeta[u.kind].name)}</span><b>${fmt(u.count)}</b></div>`).join("");
    renderShield();
  }
  function setView(view) {
    S.view = view;
    $("view-kingdom").classList.toggle("hidden", view !== "kingdom");
    $("view-map").classList.toggle("hidden", view !== "map");
    for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.dataset.view === view);
    if (view === "map") openWorld();
    tip(view);
  }
  async function openWorld() {
    if (!worldMap) {
      worldMap = new WorldMap($("world-map"), { onTap: (x, y, k) => { if (k) { haptic(); info(k.id); } } });
      for (const b of document.querySelectorAll("#view-map .tool[data-zoom]")) b.onclick = () => worldMap.zoom(b.dataset.zoom > 0 ? 1.4 : 1 / 1.4);
      $("map-home").onclick = () => worldMap.center(S.k.x, S.k.y, 18);
      $("map-legend-btn").onclick = () => $("map-legend").classList.toggle("hidden");
      $("map-legend").innerHTML = Object.entries(S.cat.terrain).map(([key, name]) => `<span><i style="background:${TILE[key]}"></i>${esc(name)}</span>`).join("") +
        `<span><i style="background:${S.k.color}"></i>أراضي الممالك</span>`;
    }
    try { S.map = await api("map"); } catch (e) { if (!S.map) return toast(reason(e.message)); }
    worldMap.setData(S.map); worldMap.resize();
    if (!openWorld.centered) { worldMap.center(S.k.x, S.k.y, 16); openWorld.centered = true; }
  }
  async function info(id) {
    try {
      const { info: k } = await api("info", { id }); const f = factionOf(k.faction);
      $("sheet-body").innerHTML = `<div class="info-head"><div class="info-emb" style="background:${esc(k.color)}">${esc(k.emblem)}</div>` +
        `<div><h2 style="margin:0">${esc(k.name)}</h2><div class="muted">👤 ${esc(k.owner)}</div></div></div>` +
        `<div class="info-rows"><div class="card"><div class="stat-k">⚔️ الفصيل</div><b>${esc(f.emblem)} ${esc(f.name)}</b></div>` +
        `<div class="card"><div class="stat-k">⭐ المستوى</div><b>${k.level}</b></div>` +
        `<div class="card"><div class="stat-k">🏙️ المدن</div><b>${k.cities}</b></div>` +
        `<div class="card"><div class="stat-k">⚡ القوة العامة</div><b>${fmt(k.power)}</b></div>` +
        `<div class="card"><div class="stat-k">🤝 التحالف</div><b>${k.alliance ? esc(k.alliance) : "بدون تحالف"}</b></div>` +
        `<div class="card"><div class="stat-k">📍 الموقع</div><b dir="ltr">(${k.x}, ${k.y})</b></div></div>` +
        (k.protected ? `<p class="muted small">🛡️ تحت حماية المبتدئ</p>` : "") +
        (S.k && k.id === S.k.id ? `<p class="muted small">👑 هذي مملكتك</p>` : "");
      $("sheet").classList.remove("hidden");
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
  $("sheet-close").onclick = () => $("sheet").classList.add("hidden");
  $("sheet").onclick = (e) => { if (e.target.id === "sheet") $("sheet").classList.add("hidden"); };
  document.addEventListener("visibilitychange", async () => {   // رجع للعبة بعد ما طلع ← آخر حالة من السيرفر
    if (document.visibilityState === "visible" && S.k) {
      try { const me = await api("me"); if (me.kingdom) { S.k = me.kingdom; renderKingdom(); } } catch (e) { /* */ }
    }
  });
  if (tg) { tg.ready(); tg.expand(); try { tg.setHeaderColor("#1c1712"); tg.setBackgroundColor("#120f0c"); } catch (e) { /* */ } }
  S.skew = 0;
  boot();
})();
