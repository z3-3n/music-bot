/* مملكة زينا — شاشة الهجوم والدفاع (المرحلة 3).
 * البحث عن خصم ← تنزيل الجنود (ضغط على الأرض برا المنطقة الحمراء) ← «هجوم!» ← السيرفر يحسب المعركة كاملة ويرجع
 * خطها الزمني ← هنا نحرّكها (جنود يمشون ويضربون، قذائف وأسهم وكرات نار، مباني تنهار لأنقاض، فخاخ تنفجر)
 * ← النتيجة. والتقارير: هجماتك ودفاعاتك مع إعادة أي معركة. الحكم كله بالسيرفر — هنا عرض بس.
 */
(function () {
  "use strict";
  let C = null;                                    // أدوات app.js
  let view = null;                                 // محرك القرية الثاني (قرية الخصم)
  const B = { mode: "", scout: null, placed: [], sel: null, multi: 1, flash: 0, play: null, busy: false, role: "attack", ward: false };
  const $ = (id) => document.getElementById(id);
  const cat = () => C.S.cat;
  const pvp = () => (C.S.k && C.S.k.pvp) || null;
  const army = () => (C.S.k && C.S.k.army) || null;
  const troop = (kind) => (cat().troops || []).concat(cat().siege || []).find((t) => t.key === kind) || { name: kind, emoji: "⚔️", range: 1 };
  const isMachine = (kind) => (cat().siege || []).some((m) => m.key === kind);
  const siege = () => (C.S.k && C.S.k.siege) || { machines: {}, per_attack: 0 };
  const isVip = () => !!(C.S.k && C.S.k.vip && C.S.k.vip.active);
  const RANGE_OF = { cannon: "#ff6b4a", archer_tower: "#ffd43b" };
  const bspec = (kind) => (cat().buildings || []).find((b) => b.key === kind);
  const sizeOf = (kind) => (bspec(kind) ? bspec(kind).size : 1);
  const battleCat = () => cat().battle || { seconds: 180, margin: 1, max_deploys: 300, defenses: [], traps: [] };
  const isTrap = (kind) => (battleCat().traps || []).includes(kind);
  const counted = (kind) => kind !== "wall" && !isTrap(kind);
  const r1 = (v) => Math.round(v * 10) / 10;

  // ─────────── أدوات العرض ───────────
  function art(kind, cls) {
    const has = (cat().troop_images || []).includes(kind);
    return has ? `<div class="${cls}" style="background-image:url('s/img/troop_${kind}.webp')"></div>` : `<div class="${cls} emoji">${troop(kind).emoji}</div>`;
  }
  function stars(n, cls) { return `<span class="${cls || "stars"}">${[0, 1, 2].map((i) => `<i class="${i < n ? "on" : ""}">★</i>`).join("")}</span>`; }
  function lootHTML(l, sign) {
    l = l || {};
    return `<span class="loot">${C.ico("gold")} ${sign || ""}${C.fmt(l.gold || 0)} &nbsp;${C.ico("elixir")} ${sign || ""}${C.fmt(l.elixir || 0)}</span>`;
  }
  function ago(at) {
    const s = Math.max(0, C.now() - at);
    if (s < 60) return "الحين";
    if (s < 3600) return `قبل ${Math.floor(s / 60)} د`;
    if (s < 86400) return `قبل ${Math.floor(s / 3600)} س`;
    return `قبل ${Math.floor(s / 86400)} ي`;
  }
  function shieldLeft() { const p = pvp(); return p && p.shield ? Math.max(0, p.shield - C.now()) : 0; }

  // ─────────── الحالة بالقرية (الشارة والحماية) ───────────
  function onState() {
    const p = pvp();
    if (!p) return;
    const badge = $("attack-badge");
    if (badge) { badge.textContent = p.unseen; badge.classList.toggle("hidden", !p.unseen); }
    if (p.unseen > (B.unseenShown || 0) && B.mode !== "play") {        // تنبيه مرة وحدة لكل تقرير جديد
      C.toast(`🛡️ انهجم عليك${p.unseen > 1 ? ` ${p.unseen} مرات` : ""} — شوف التقارير من زر «⚔️ هجوم»`); C.haptic("heavy");
    }
    B.unseenShown = p.unseen;
    tick();
  }
  function tick() {
    const p = pvp(), el = $("k-pvp");
    if (p && el) {
      const left = shieldLeft();
      el.innerHTML = `🏆 ${C.fmt(p.trophies)}${left > 0 ? ` <span class="shield">🛡️ ${C.fmtTime(left)}</span>` : ""}`;
    }
    if (B.mode === "plan" && B.scout) {
      const left = B.scout.expires - C.now();
      $("b-clock").textContent = "⏳ " + clock(left);
      if (left <= 0 && !B.busy) { C.toast("⌛ انتهى وقت الاستكشاف — دوّر من جديد"); exit(); }
    }
  }
  function clock(sec) { sec = Math.max(0, Math.ceil(sec)); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; }

  // ─────────── نافذة الهجوم ───────────
  function readyTroops() {
    const a = army(), m = siege().machines || {};
    const men = a ? (cat().troops || []).filter((t) => (a.troops[t.key] || {}).count > 0) : [];
    return men.concat((cat().siege || []).filter((t) => m[t.key] > 0));
  }
  function haveOf(kind) {
    if (isMachine(kind)) return siege().machines[kind] || 0;
    const a = army();
    return a && a.troops[kind] ? a.troops[kind].count : 0;
  }
  function levelOf(kind) { return isMachine(kind) ? siege().level : (army().troops[kind] || {}).level; }
  function machinesPlaced() { return B.placed.filter((p) => isMachine(p[0])).length; }
  function open() {
    const p = pvp(), a = army();
    if (!p || !a) return;
    const have = readyTroops(), left = shieldLeft(), men = have.filter((t) => !isMachine(t.key)), sg = siege();
    const shield = left > 0 ? `<div class="b-shield"><b>🛡️ ${p.shield_kind === "new" ? "حماية اللاعب الجديد" : "حماية بعد الدفاع"} — باقي ${C.fmtTime(left)}</b>
      <p>ما أحد يقدر يهاجمك وهي شغالة. <b>لو هاجمت لاعب تنتهي حمايتك فوراً.</b> الهجوم على القرى المهجورة ما يلغيها.</p></div>` : "";
    C.sheet(`<div class="battle-sheet">
      <h2>⚔️ الهجوم</h2>
      <div class="b-me"><span>🏆 كؤوسك <b>${C.fmt(p.trophies)}</b></span><span>${men.reduce((n, t) => n + a.troops[t.key].count, 0)} جندي جاهز${have.length > men.length ? ` • 🛠️ ${have.filter((t) => isMachine(t.key)).reduce((n, t) => n + haveOf(t.key), 0)} آلة` : ""}</span></div>
      ${shield}
      ${have.length ? `<div class="b-army">${have.map((t) => `<div class="chip ${isMachine(t.key) ? "machine" : ""}">${art(t.key, "c-art")}<span class="c-n">×${C.fmt(haveOf(t.key))}</span><span class="c-lv">${levelOf(t.key)}</span></div>`).join("")}</div>`
        : `<p class="a-empty">ما عندك جيش جاهز — درّب جنود من الثكنة أول ⚔️</p>`}
      ${sg.workshop ? `<p class="b-rules">🛠️ تنزّل ${sg.per_attack} ${sg.per_attack > 1 ? "آلات" : "آلة"} حصار بكل هجوم${isVip() ? " 👑" : ""}. المنجنيق يهد المدافع والأبراج من بعيد — نزّله أول قبل الجنود.</p>` : ""}
      <button class="btn gold big" data-bact="find" ${have.length ? "" : "disabled"}>🔎 ابحث عن خصم <small>${C.costHTML("gold", p.cost)}</small></button>
      <button class="btn" data-bact="reports">📜 التقارير والإعادات ${p.unseen ? `<b class="badge">${p.unseen}</b>` : ""}</button>
      <p class="b-rules">الخصم بنفس مستوى قلعتك تقريباً. لو ما فيه لاعب مناسب تطلع لك قرية مهجورة (غنيمتها من اللعبة). كل جندي تنزله ينصرف بعد المعركة. النجوم: ⭐ ٥٠٪ • ⭐ تدمير القلعة • ⭐ ١٠٠٪.</p>
    </div>`);
  }
  async function find() {
    if (B.busy) return;
    B.busy = true;
    try {
      const res = await C.api("find_opponent", { rid: C.rid() }, true);
      C.apply(res);
      C.closeSheet();
      enterPlan(res.scout);
      C.haptic("ok");
    } catch (e) { C.fail(e); } finally { B.busy = false; }
  }

  // ─────────── شاشة المعركة ───────────
  function ensureView() {
    if (view) return view;
    view = window.ZKVillage.create($("bcanvas"), {
      grid: cat().grid, sizeOf, sprites: cat().images || [], troopSprites: cat().troop_images || [],
      troopEmoji: (kind) => troop(kind).emoji,
      onTapTile: tapTile, units, underlay, overlay,
    });
    view.setClock(C.now);
    window.zkBattleView = view;                      // (اختبارات الواجهة)
    return view;
  }
  function showScreen(on) {
    $("battle").classList.toggle("hidden", !on);
    $("game").classList.toggle("hidden", on);
    const main = C.village();
    if (main) main.pause(on);
    if (view) { view.pause(!on); if (on) view.resize(); }
  }
  function itemsOf(list) { return list.map((b) => ({ id: b.id, kind: b.kind, level: b.level, x: b.x, y: b.y, rot: 0 })); }
  function center(list) {
    const castle = list.find((b) => b.kind === "castle");
    if (castle) view.centerOn(castle.x, castle.y - 2, 4);
  }

  function enterPlan(scout) {
    ensureView();
    B.mode = "plan"; B.scout = scout; B.placed = []; B.play = null; B.role = "attack";
    const have = readyTroops();
    B.sel = have.length ? have[0].key : null;
    showScreen(true);
    view.setData(itemsOf(scout.buildings), C.now());
    center(scout.buildings);
    $("b-name").textContent = scout.name;
    $("b-sub").innerHTML = scout.pve ? "🏚️ قرية مهجورة • بدون كؤوس" : `🏰 قلعة ${scout.castle} • 🏆 ${C.fmt(scout.trophies)}`;
    $("b-loot").innerHTML = `<small>الغنيمة المتاحة</small>${lootHTML(scout.loot)}`;
    $("b-loot").classList.remove("hidden");
    $("b-score").classList.add("hidden");
    $("b-bar").classList.remove("hidden");
    $("b-play").classList.add("hidden");
    $("b-next").innerHTML = `⏭️ التالي <small>${C.costHTML("gold", pvp().cost)}</small>`;
    B.ward = false;
    hint(scout.hawk && (scout.traps || []).length ? `🦅 عين الصقر: شايف ${scout.traps.length} فخ رمال (الدوائر الصفرا)` : "👆 اختر جندي من تحت واضغط على الأرض برا المنطقة الحمراء");
    bar();
    tick();
  }
  function hint(text) { const h = $("b-hint"); h.textContent = text || ""; h.classList.toggle("hidden", !text); }
  function leftOf(kind) {
    return haveOf(kind) - B.placed.filter((p) => p[0] === kind).length;
  }
  function bar() {
    const have = readyTroops();
    $("b-troops").innerHTML = have.map((t) => {
      const n = leftOf(t.key);
      const capped = isMachine(t.key) && machinesPlaced() >= siege().per_attack;
      return `<button class="b-chip ${B.sel === t.key ? "on" : ""} ${n <= 0 || capped ? "out" : ""} ${isMachine(t.key) ? "machine" : ""}" data-troop="${t.key}">${art(t.key, "c-art")}<span class="c-n">×${n}</span></button>`;
    }).join("") || `<p class="a-empty">ما بقى جنود</p>`;
    const w = $("b-ward");
    if (w) {
      w.classList.toggle("on", B.ward); w.classList.toggle("locked", !isVip());
      w.innerHTML = isVip() ? `🛡️ درع الرمال ${B.ward ? "✓" : ""}` : "🔒 درع الرمال 👑";
    }
    $("b-go").disabled = !B.placed.length;
    $("b-undo").disabled = !B.placed.length;
    $("b-multi").textContent = "×" + B.multi;
    $("b-go").innerHTML = B.placed.length ? `⚔️ هجوم! <small>${B.placed.length} جندي</small>` : "⚔️ هجوم!";
  }

  // منطقة الإنزال (نفس قاعدة السيرفر: برا الأرض ممنوع، ولاصق بأي مبنى ظاهر ممنوع)
  function deployOk(x, y) {
    const G = cat().grid, m = battleCat().margin;
    if (!(x >= 0 && x <= G && y >= 0 && y <= G)) return false;
    for (const b of B.scout.buildings) {
      const s = b.s || sizeOf(b.kind);
      if (b.x - m < x && x < b.x + s + m && b.y - m < y && y < b.y + s + m) return false;
    }
    return true;
  }
  function spot() {                                  // (للاختبار) أول مكان مسموح على الحواف
    const G = cat().grid;
    for (let i = 0; i <= G * 2; i++) {
      for (const [x, y] of [[i / 2, 0.3], [0.3, i / 2], [i / 2, G - 0.3], [G - 0.3, i / 2]]) if (deployOk(x, y)) return { x, y };
    }
    return null;
  }
  function tapTile(t) {
    if (B.mode !== "plan") return B.mode === "play";
    if (!B.sel) { C.toast("اختر جندي من تحت أول 👇"); return true; }
    const x = r1(t.x), y = r1(t.y);
    if (!deployOk(x, y)) {
      B.flash = performance.now();
      C.toast("❌ ما تقدر تنزل هنا — برا المنطقة الحمراء", "bad"); C.haptic("bad");
      return true;
    }
    let n = 0;
    const machine = isMachine(B.sel);
    if (machine && machinesPlaced() >= siege().per_attack) {
      C.toast("❌ " + C.reasonText({ reason: "siege_limit", limit: siege().per_attack, vip: isVip() }), "bad"); C.haptic("bad");
      return true;
    }
    for (let i = 0; i < (machine ? 1 : B.multi); i++) {
      if (leftOf(B.sel) <= 0) break;
      if (B.placed.length >= battleCat().max_deploys) break;
      const a = i * 2.4, rr = i ? 0.35 : 0;
      let px = r1(x + Math.cos(a) * rr), py = r1(y + Math.sin(a) * rr);
      if (!deployOk(px, py)) { px = x; py = y; }                 // على الحافة ← بنفس النقطة
      B.placed.push([B.sel, px, py]); n++;
    }
    if (!n) { C.toast(`خلص ${troop(B.sel).name}`); return true; }
    const p = view.tileScreen(x, y);
    view.spawnAt("dust", p.x, p.y, 8);
    C.haptic("light");
    const usable = (k) => leftOf(k) > 0 && !(isMachine(k) && machinesPlaced() >= siege().per_attack);
    if (!usable(B.sel)) { const nxt = readyTroops().find((tr) => usable(tr.key)); if (nxt) B.sel = nxt.key; }
    hint("");
    bar();
    return true;
  }

  // ─────────── الرسم فوق قرية الخصم ───────────
  function drawTroop(ctx, p, z, kind, o) {
    o = o || {};
    const h = view.figure(ctx, kind, p.x, p.y, o);       // هيكل المشي المشترك مع القرية (رجلين وجسم)
    if (o.hp != null && o.hp < 1) view.bar(p.x, p.y - h - 8, o.hp, null, 26);
  }
  function units() {
    if (B.mode === "plan") {
      return B.placed.map(([kind, x, y], i) => ({ unit: true, x, y, draw: (ctx, p, z) => drawTroop(ctx, p, z, kind, { alpha: 0.95, seed: i }) }));
    }
    if (B.mode === "play" && B.play) return playUnits();
    return [];
  }
  function underlay(ctx) {
    if (B.mode !== "plan" || !B.scout) return;
    const m = battleCat().margin, strong = performance.now() - B.flash < 700;
    ctx.fillStyle = strong ? "rgba(255,50,50,0.38)" : "rgba(255,60,60,0.13)";
    ctx.strokeStyle = strong ? "rgba(255,120,120,0.9)" : "rgba(255,110,110,0.35)"; ctx.lineWidth = 1;
    for (const b of B.scout.buildings) {
      const s = b.s || sizeOf(b.kind), fp = view.footprint(b.x - m, b.y - m, s + 2 * m);
      ctx.beginPath(); fp.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y))); ctx.closePath(); ctx.fill(); ctx.stroke();
    }
    const sel = B.sel ? troop(B.sel) : null;
    for (const b of B.scout.buildings) {                       // مدى المدافع والأبراج (ومقارنته بمدى الجندي المختار)
      if (!RANGE_OF[b.kind] || !b.range) continue;
      const s = b.s || sizeOf(b.kind);
      ring(ctx, b.x + s / 2, b.y + s / 2, b.range, RANGE_OF[b.kind], 0.45);
      if (sel && sel.range > b.range) ring(ctx, b.x + s / 2, b.y + s / 2, sel.range, "#8ff0a0", 0.5, true);  // المنجنيق يضرب من هنا وهو برا مداه
    }
    if (B.scout.hawk) {                                        // 🦅 عين الصقر (VIP): الفخاخ المخفية
      const t = performance.now() / 1000;
      for (const tr of B.scout.traps || []) {
        const cx = tr.x + (tr.s || 1) / 2, cy = tr.y + (tr.s || 1) / 2;
        ring(ctx, cx, cy, tr.trigger || 1, "#ffd43b", 0.6 + 0.3 * Math.sin(t * 4));
        const p = view.tileScreen(cx, cy);
        ctx.font = `${Math.round(16 + 6 * view.zoom)}px system-ui, sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(B.ward ? "🛡️" : "🌀", p.x, p.y);
      }
    }
  }
  function ring(ctx, cx, cy, r, color, alpha, dashed) {        // دائرة على الأرض (بالمربعات) ← شكل بيضاوي بالشاشة
    const N = 48;
    ctx.save();
    ctx.globalAlpha = alpha; ctx.strokeStyle = color; ctx.lineWidth = 2;
    if (dashed && ctx.setLineDash) ctx.setLineDash([6, 6]);
    ctx.beginPath();
    for (let i = 0; i <= N; i++) {
      const a = i / N * Math.PI * 2, p = view.tileScreen(cx + Math.cos(a) * r, cy + Math.sin(a) * r);
      if (i) ctx.lineTo(p.x, p.y); else ctx.moveTo(p.x, p.y);
    }
    ctx.stroke();
    ctx.globalAlpha = alpha * 0.18; ctx.fillStyle = color; ctx.fill();
    ctx.restore();
  }
  function overlay(ctx) {
    if (B.mode === "play" && B.play) stepPlay(ctx);
  }

  // ─────────── الهجوم ───────────
  function go() {
    if (!B.placed.length || B.busy) return;
    const left = shieldLeft();
    if (!B.scout.pve && left > 0) {
      C.sheet(`<div class="battle-sheet"><h2>🛡️ حمايتك بتنتهي</h2>
        <p class="b-warn">عندك ${pvp().shield_kind === "new" ? "حماية اللاعب الجديد" : "حماية"} (باقي <b>${C.fmtTime(left)}</b>).<br>
        <b>إذا هاجمت «${C.esc(B.scout.name)}» تنتهي حمايتك فوراً</b> ويقدر غيرك يهاجمك.</p>
        <p class="b-rules">تقدر تهاجم القرى المهجورة بدون ما تنلغي الحماية.</p>
        <button class="btn red big" data-bact="confirm">⚔️ هاجم وأنهِ الحماية</button>
        <button class="btn" data-bact="close">رجوع</button></div>`);
      return;
    }
    attack(false);
  }
  async function attack(drop) {
    if (B.busy) return;
    B.busy = true;
    $("b-go").disabled = true;
    hint("⚔️ الجنود ينزلون…");
    try {
      const body = { rid: C.rid(), deploys: B.placed, drop_shield: !!drop };
      if (B.ward) body.sand_ward = true;
      const res = await C.api("attack", body, true);
      C.apply(res);
      C.closeSheet();
      C.haptic("heavy");
      startPlay(res.arena, res.timeline, res.battle, "attack");
    } catch (e) {
      C.fail(e); hint(""); bar();
      if (e && (e.reason === "scout_expired" || e.reason === "no_scout" || e.reason === "target_gone")) exit();
    } finally { B.busy = false; }
  }

  // ─────────── تشغيل المعركة (من الخط الزمني) ───────────
  function startPlay(arena, tl, result, role) {
    ensureView();
    showScreen(true);
    B.mode = "play"; B.role = role;
    const byId = new Map(arena.map((b) => [b.id, Object.assign({}, b, { s: b.s || sizeOf(b.kind) })]));
    const trapAt = new Map((tl.traps || []).map(([t, id]) => [id, t]));
    const total = arena.filter((b) => counted(b.kind)).length || 1;
    B.play = {
      tl, result, byId, trapAt, total, t: 0, base: 0, at: performance.now(), speed: 1, done: false, shown: false,
      fall: 0, shot: 0, trap: 0, fallen: new Set(), shots: [], pct: 0, stars: 0, castle: false, lastShot: new Map(),
      units: tl.units.map((u) => Object.assign({ idx: 0, hidx: 0, puff: false }, u)),
    };
    rebuild();
    center(arena);
    $("b-name").textContent = role === "attack" ? result.name : `🛡️ دفاعك`;
    $("b-sub").innerHTML = role === "attack" ? (result.pve ? "🏚️ قرية مهجورة" : "⚔️ هجوم") : `ضد «${C.esc(result.attacker || "")}»`;
    $("b-loot").classList.add("hidden");
    $("b-score").classList.remove("hidden");
    $("b-bar").classList.add("hidden");
    $("b-play").classList.remove("hidden");
    $("b-speed").textContent = "×1";
    hint("");
    score();
  }
  function rebuild() {                               // المباني الحالية: المنهار ← أنقاض، والفخ يبان لما ينفجر
    const P = B.play, out = [];
    for (const b of P.byId.values()) {
      if (isTrap(b.kind)) { if (B.role === "defense" || (P.trapAt.has(b.id) && P.trapAt.get(b.id) <= P.t)) out.push({ id: b.id, kind: b.kind, level: b.level, x: b.x, y: b.y }); continue; }
      if (P.fallen.has(b.id)) { if (b.kind !== "wall") out.push({ id: b.id, kind: "rubble", size: b.s, level: 1, x: b.x, y: b.y }); continue; }
      out.push({ id: b.id, kind: b.kind, level: b.level, x: b.x, y: b.y });
    }
    view.setData(out, C.now());
  }
  function nowT() { const P = B.play; return Math.min(P.tl.dur, P.base + (performance.now() - P.at) / 1000 * P.speed); }
  function setSpeed(v) { const P = B.play; P.base = nowT(); P.at = performance.now(); P.speed = v; }
  function hpAt(log, t, idx) {                       // سجل [t، hp] تصاعدي ← القيمة عند t
    let v = log && log.length ? log[0][1] : null;
    if (!log) return v;
    for (let i = 0; i < log.length && log[i][0] <= t; i++) v = log[i][1];
    return v;
  }
  function posAt(u, t) {
    const k = u.p;
    if (!k.length || t < k[0][0]) return null;
    let i = u.idx;
    if (i >= k.length || k[i][0] > t) i = 0;
    while (i + 1 < k.length && k[i + 1][0] <= t) i++;
    u.idx = i;
    if (!u.cum) {                                     // المسافة المقطوعة عند كل نقطة ← الخطوات على قد المشي
      u.cum = [0];
      for (let j = 1; j < k.length; j++) {
        const moved = k[j - 1][3] === 0 ? Math.hypot(k[j][1] - k[j - 1][1], k[j][2] - k[j - 1][2]) : 0;
        u.cum.push(u.cum[j - 1] + moved);
      }
    }
    const a = k[i], b = k[i + 1];
    let x = a[1], y = a[2], dx = 0, dy = 0, dist = u.cum[i];
    if (a[3] === 0 && b && (b[1] !== a[1] || b[2] !== a[2])) {
      const f = Math.min(1, (t - a[0]) / Math.max(0.001, b[0] - a[0]));
      dx = b[1] - a[1]; dy = b[2] - a[2];
      x = a[1] + dx * f; y = a[2] + dy * f;
      dist += Math.hypot(dx, dy) * f;
    }
    return { x, y, target: a[3], since: a[0], dx, dy, dist };
  }
  function bcenter(id) { const b = B.play.byId.get(id); return b ? { x: b.x + b.s / 2, y: b.y + b.s / 2 } : null; }
  function playUnits() {
    const P = B.play, t = P.t, out = [];
    for (const u of P.units) {
      const q = posAt(u, t);
      if (!q) continue;
      const dead = u.d != null && t >= u.d;
      if (dead) {
        if (!u.puff) { u.puff = true; const s = view.tileScreen(q.x, q.y); view.spawnAt("smoke", s.x, s.y - 10, 4, "rgba(90,80,70,0.28)"); }
        if (t > u.d + 1.4) continue;
      }
      const hit = (cat().troop_hit || {})[u.k] || 1;
      let flip = u.flip || false, lunge = 0, lean = 0, move = 0;
      if (!dead && q.target !== 0) {
        const c = q.target > 0 ? bcenter(q.target) : (() => { const o = P.units[-q.target - 1]; return o ? posAt(o, t) : null; })();
        if (c) {
          const sx = (c.x - c.y) - (q.x - q.y);
          flip = sx < 0;
          const phase = ((t - q.since) % hit) / hit;
          if (troop(u.k).range >= 2 || q.target < 0) {
            const n = Math.floor((t - q.since) / hit);
            const key = u.i + ":" + q.target;
            if (P.lastShot.get(key) !== n) {
              P.lastShot.set(key, n);
              const kind = u.k === "wizard" ? "fire" : q.target < 0 ? "heal" : u.k === "catapult" ? "rock" : u.k === "siege_cannon" ? "ball" : "arrow";
              P.shots.push({ kind, from: { x: q.x, y: q.y, lift: 0.6 }, to: { x: c.x, y: c.y, lift: q.target > 0 ? 0.8 : 0.5 }, t0: t, dur: kind === "rock" ? 1.1 : kind === "ball" ? 0.5 : 0.35, unit: u.k });
            }
            lean = -0.08 * Math.max(0, 1 - phase * 4);           // ارتداد خفيف مع كل رمية/علاج
          } else {
            const sw = Math.sin(phase * Math.PI);                 // ضربة: يندفع ويميل لقدام وبعدين يرجع
            lunge = sw * 6 * view.zoom * (flip ? -1 : 1);
            lean = sw * 0.22;
          }
        }
      } else if (!dead && (q.dx || q.dy)) {
        if (Math.abs(q.dx - q.dy) > 0.001) flip = (q.dx - q.dy) < 0;
        move = 1;
      }
      u.flip = flip;
      const hp = hpAt(u.h, t), fall = dead ? Math.min(1, (t - u.d) / 0.35) : 0;
      const o = { flip, lunge, lean, move, phase: q.dist / (2 * view.stride), seed: u.i, fall,
        alpha: dead ? Math.max(0, 1 - Math.max(0, t - u.d - 0.6) / 0.8) : 1, hp: dead ? null : hp / u.hp };
      out.push({ unit: true, x: q.x, y: q.y, draw: (ctx, p, z) => drawTroop(ctx, p, z, u.k, o) });
    }
    return out;
  }
  function screenOfTile(pt) { const s = view.tileScreen(pt.x, pt.y); return { x: s.x, y: s.y - (pt.lift || 0) * 64 * view.zoom }; }
  function stepPlay(ctx) {
    const P = B.play;
    const t = P.t = nowT();
    const tl = P.tl;
    let changed = false;
    while (P.fall < tl.fall.length && tl.fall[P.fall][0] <= t) {          // انهيار مبنى
      const id = tl.fall[P.fall][1], b = P.byId.get(id);
      P.fallen.add(id); P.fall++; changed = true;
      if (b) {
        const c = view.tileScreen(b.x + b.s / 2, b.y + b.s / 2);
        view.spawnAt("dust", c.x, c.y, b.kind === "wall" ? 6 : 26);
        if (b.kind !== "wall") { view.spawnAt("spark", c.x, c.y - 20, 14, "#ffb347"); view.ring(c.x, c.y); }
        if (counted(b.kind)) {
          P.pct = Math.floor(tl.fall.slice(0, P.fall).filter(([, i]) => { const x = P.byId.get(i); return x && counted(x.kind); }).length * 100 / P.total);
          if (b.kind === "castle") { P.castle = true; view.floatAt(c.x, c.y - 60, "🏰 القلعة طاحت!", "#ffd43b", true); C.haptic("heavy"); }
          score();
        }
      }
    }
    while (P.trap < tl.traps.length && tl.traps[P.trap][0] <= t) {       // فخ ينفجر
      const id = tl.traps[P.trap][1], b = P.byId.get(id);
      P.trap++; changed = true;
      if (b) {
        const c = view.tileScreen(b.x + 0.5, b.y + 0.5);
        view.spawnAt("dust", c.x, c.y, 30); view.spawnAt("spark", c.x, c.y - 10, 16, "#ffcf6b"); view.ring(c.x, c.y);
        if (tl.ward) { view.spawnAt("spark", c.x, c.y - 20, 18, "#8fe3ff"); view.floatAt(c.x, c.y - 30, "🛡️ الدرع صدّ الفخ", "#8fe3ff", true); }
        else view.floatAt(c.x, c.y - 30, "🌀 فخ!", "#ffe066", true);
      }
    }
    while (P.shot < tl.shots.length && tl.shots[P.shot][0] <= t) {       // طلقة دفاع
      const [t0, did, ui] = tl.shots[P.shot++];
      const d = P.byId.get(did), u = P.units[ui];
      if (!d || !u) continue;
      const q = posAt(u, t0) || { x: d.x, y: d.y };
      P.shots.push({ kind: d.kind === "cannon" ? "ball" : "arrow", from: { x: d.x + d.s / 2, y: d.y + d.s / 2, lift: 1.0 }, to: { x: q.x, y: q.y, lift: 0.4 }, t0, dur: d.kind === "cannon" ? 0.45 : 0.3 });
    }
    if (changed) rebuild();
    drawShots(ctx, t);
    for (const b of P.byId.values()) {                                   // أشرطة صحة المباني المضروبة
      if (P.fallen.has(b.id) || isTrap(b.kind)) continue;
      const hp = hpAt(tl.hp[String(b.id)], t);
      if (hp == null || hp >= b.hp) continue;
      const top = view.topOf(b.id);
      if (top) view.bar(top.x, top.y - 4, hp / b.hp, null, 40);
    }
    $("b-clock").textContent = "⏱️ " + clock(battleCat().seconds - t);
    if (t >= tl.dur && !P.done) { P.done = true; setTimeout(result, 900); }
  }
  function drawShots(ctx, t) {
    const P = B.play;
    P.shots = P.shots.filter((s) => t - s.t0 <= s.dur && t >= s.t0);
    for (const s of P.shots) {
      const f = (t - s.t0) / s.dur, a = screenOfTile(s.from), b = screenOfTile(s.to);
      const arc = s.kind === "rock" ? Math.sin(f * Math.PI) * 150 * view.zoom
        : (s.kind === "ball" || s.kind === "fire") ? Math.sin(f * Math.PI) * 40 * view.zoom : Math.sin(f * Math.PI) * 14 * view.zoom;
      const x = a.x + (b.x - a.x) * f, y = a.y + (b.y - a.y) * f - arc;
      ctx.save();
      if (s.kind === "ball") { ctx.fillStyle = "#222"; ctx.beginPath(); ctx.arc(x, y, 4.5 * view.zoom + 1.5, 0, Math.PI * 2); ctx.fill(); }
      else if (s.kind === "rock") {                                    // صخرة المنجنيق: تدور بقوس عالي وظلها على الأرض
        const gx = a.x + (b.x - a.x) * f, gy = a.y + (b.y - a.y) * f, r = 7 * view.zoom + 3;
        ctx.fillStyle = "rgba(0,0,0,0.22)"; ctx.beginPath(); ctx.ellipse(gx, gy, r * (0.6 + 0.4 * f), r * 0.35, 0, 0, Math.PI * 2); ctx.fill();
        ctx.translate(x, y); ctx.rotate(f * 9);
        ctx.fillStyle = "#7d6b58"; ctx.strokeStyle = "#4a3c2e"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(-r, -r * 0.3); ctx.lineTo(-r * 0.4, -r); ctx.lineTo(r * 0.6, -r * 0.8); ctx.lineTo(r, 0); ctx.lineTo(r * 0.5, r * 0.85); ctx.lineTo(-r * 0.6, r * 0.7); ctx.closePath();
        ctx.fill(); ctx.stroke();
      }
      else if (s.kind === "fire") {
        const g = ctx.createRadialGradient(x, y, 1, x, y, 10 * view.zoom + 4);
        if (g) { g.addColorStop(0, "rgba(255,240,160,1)"); g.addColorStop(0.5, "rgba(255,120,20,0.9)"); g.addColorStop(1, "rgba(255,60,0,0)"); ctx.fillStyle = g; }
        else ctx.fillStyle = "#ff7a1a";
        ctx.beginPath(); ctx.arc(x, y, 10 * view.zoom + 4, 0, Math.PI * 2); ctx.fill();
      } else if (s.kind === "heal") {
        ctx.fillStyle = "rgba(120,255,170,0.85)"; ctx.beginPath(); ctx.arc(b.x, b.y, (4 + f * 16) * view.zoom, 0, Math.PI * 2); ctx.globalAlpha = 1 - f; ctx.fill();
      } else {
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        ctx.translate(x, y); ctx.rotate(ang); ctx.strokeStyle = "#5a3a1a"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(-8 * view.zoom, 0); ctx.lineTo(6 * view.zoom, 0); ctx.stroke();
        ctx.fillStyle = "#ddd"; ctx.beginPath(); ctx.moveTo(8 * view.zoom, 0); ctx.lineTo(4 * view.zoom, -2.5); ctx.lineTo(4 * view.zoom, 2.5); ctx.fill();
      }
      ctx.restore();
      if (f > 0.9 && !s.hit) {
        s.hit = true;
        if (s.kind === "ball" || s.kind === "fire") view.spawnAt("spark", b.x, b.y, s.kind === "fire" ? 8 : 4, s.kind === "fire" ? "#ff9a3c" : "#ffe066");
        if (s.kind === "rock") { view.spawnAt("dust", b.x, b.y, 14); view.spawnAt("spark", b.x, b.y - 6, 8, "#ffb347"); view.ring(b.x, b.y); }
      }
    }
  }
  function score() {
    const P = B.play;
    const n = (P.pct >= 50 ? 1 : 0) + (P.castle ? 1 : 0) + (P.pct >= 100 ? 1 : 0);
    if (n > P.stars) { P.stars = n; const el = $("b-stars"); el.classList.remove("pop"); void el.offsetWidth; el.classList.add("pop"); C.haptic("ok"); }
    $("b-stars").innerHTML = [0, 1, 2].map((i) => `<i class="${i < P.stars ? "on" : ""}">★</i>`).join("");
    $("b-pct").textContent = P.pct + "%";
  }
  function result() {
    const P = B.play;
    if (!P || P.shown) return;
    P.shown = true;
    const r = P.result || {}, win = r.stars > 0;
    let body;
    if (B.role === "attack") {
      const used = Object.entries(r.used || {}).map(([k, n]) => `${art(k, "c-art")}<span class="c-n">×${n}</span>`).map((h) => `<div class="chip">${h}</div>`).join("");
      body = `<h2 class="${win ? "win" : "lose"}">${win ? "🏆 انتصار!" : "💔 خسارة"}</h2>
        ${stars(r.stars, "stars big")}
        <p class="b-pct-big">${r.pct}% تدمير</p>
        <div class="b-res"><div><small>الغنيمة</small>${lootHTML(r.loot, "+")}</div>
        ${r.pve ? `<div><small>قرية مهجورة</small><b>بدون كؤوس</b></div>` : `<div><small>الكؤوس</small><b class="${r.trophies >= 0 ? "up" : "down"}">🏆 ${r.trophies >= 0 ? "+" : ""}${r.trophies}</b></div>`}</div>
        ${r.shield_dropped ? `<p class="b-warn">🛡️ حمايتك انتهت لأنك هاجمت لاعب.</p>` : ""}
        ${used ? `<p class="sub">الجنود المستخدمين</p><div class="b-army">${used}</div>` : ""}`;
    } else {
      body = `<h2 class="${win ? "lose" : "win"}">${win ? "🛡️ انهجمت قريتك" : "🛡️ دفاعك صمد!"}</h2>
        ${stars(r.stars, "stars big")}<p class="b-pct-big">${r.pct}% تدمير</p>
        <div class="b-res"><div><small>خسرت</small>${lootHTML(r.lost, "−")}</div><div><small>الكؤوس</small><b class="${(r.d_trophies || 0) >= 0 ? "up" : "down"}">🏆 ${(r.d_trophies || 0) >= 0 ? "+" : ""}${r.d_trophies || 0}</b></div></div>`;
    }
    C.sheet(`<div class="battle-sheet result">${body}
      <button class="btn gold big" data-bact="home">🏠 رجوع للقرية</button>
      <button class="btn" data-bact="again">🎬 شوف المعركة مرة ثانية</button></div>`);
    if (win && B.role === "attack") { const c = $("bcanvas").getBoundingClientRect(); view.spawnAt("confetti", c.width / 2, c.height / 3, 60); }
    C.haptic(win === (B.role === "attack") ? "ok" : "bad");
  }
  function again() {
    const P = B.play;
    if (!P) return;
    C.closeSheet();
    startPlay([...P.byId.values()], P.tl, P.result, B.role);
  }
  function exit() {
    B.mode = ""; B.play = null; B.scout = null; B.placed = [];
    C.closeSheet();
    showScreen(false);
    C.refresh();
  }
  async function leave() {
    if (B.mode === "plan") {
      try { await C.api("leave_battle", { rid: C.rid() }, true); } catch (_) { /* الحجز ينتهي لحاله */ }
    }
    exit();
  }

  // ─────────── التقارير والإعادة ───────────
  async function reports() {
    C.sheet(`<div class="battle-sheet"><h2>📜 التقارير</h2><p class="sub">جاري التحميل…</p></div>`);
    try {
      const res = await C.api("battles", {});
      const rows = res.battles.map((b) => `<li class="rep ${b.role} ${b.new ? "new" : ""}">
        <i>${b.role === "attack" ? "⚔️" : "🛡️"}</i>
        <div class="rep-main"><b>${b.role === "attack" ? "هجومك على" : "هجوم من"} «${C.esc(b.name)}»${b.new ? ` <span class="badge">جديد</span>` : ""}</b>
          <span>${stars(b.stars)} ${b.pct}% • ${lootHTML(b.loot, b.role === "attack" ? "+" : "−")}${b.pve ? "" : ` • 🏆 ${b.trophies >= 0 ? "+" : ""}${b.trophies}`}</span>
          <small>${ago(b.at)}</small></div>
        ${b.replay ? `<button class="round" data-bact="replay" data-id="${b.id}" aria-label="إعادة">▶️</button>` : ""}</li>`).join("");
      C.sheet(`<div class="battle-sheet"><h2>📜 التقارير</h2><ul class="reps">${rows || "<li class='a-empty'>ما فيه معارك للحين</li>"}</ul></div>`);
      if (res.battles.some((b) => b.new)) { try { C.apply(await C.api("battles_seen", { rid: C.rid() }, true)); } catch (_) { /* المرة الجاية */ } }
    } catch (e) { C.sheet(`<div class="battle-sheet"><h2>📜 التقارير</h2><p class="why">${C.esc(C.reasonText(e))}</p></div>`); }
  }
  async function replay(id) {
    if (B.busy) return;
    B.busy = true;
    try {
      const res = await C.api("replay", { id });
      C.closeSheet();
      const r = Object.assign({}, res.battle);
      if (res.role === "defense") r.attacker = res.attacker || "";
      startPlay(res.arena, res.timeline, r, res.role);
    } catch (e) { C.fail(e); } finally { B.busy = false; }
  }

  // ─────────── الأزرار ───────────
  function bind() {
    $("btn-attack").addEventListener("click", () => { C.haptic("light"); open(); });
    $("sheet-body").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-bact]");
      if (!btn) return;
      const act = btn.dataset.bact;
      if (act === "find") find();
      else if (act === "reports") reports();
      else if (act === "replay") replay(Number(btn.dataset.id));
      else if (act === "confirm") { C.closeSheet(); attack(true); }
      else if (act === "close") C.closeSheet();
      else if (act === "home") exit();
      else if (act === "again") again();
    });
    $("b-troops").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-troop]");
      if (!chip) return;
      B.sel = chip.dataset.troop; C.haptic("light"); bar();
    });
    $("b-undo").addEventListener("click", () => { B.placed.pop(); bar(); });
    $("b-ward").addEventListener("click", () => {
      if (!isVip()) { C.toast("🛡️ درع الرمال لـ VIP بس 👑"); if (window.ZKVip) window.ZKVip.open(); return; }
      B.ward = !B.ward; C.haptic("light"); bar();
      if (B.ward) C.toast("🛡️ درع الرمال شغال — فخاخ الرمال ما تضر جيشك بهالهجوم", "good");
    });
    $("b-multi").addEventListener("click", () => { B.multi = B.multi === 1 ? 5 : 1; bar(); });
    $("b-go").addEventListener("click", go);
    $("b-next").addEventListener("click", async () => { if (B.busy) return; B.placed = []; await find(); });
    $("b-leave").addEventListener("click", leave);
    $("b-speed").addEventListener("click", () => {
      if (!B.play) return;
      const v = B.play.speed === 1 ? 2 : B.play.speed === 2 ? 4 : 1;
      setSpeed(v); $("b-speed").textContent = "×" + v;
    });
    $("b-skip").addEventListener("click", () => { if (B.play) { B.play.base = B.play.tl.dur; B.play.at = performance.now(); } });
  }

  window.ZKBattle = {
    init(core) { C = core; bind(); },
    onState, tick, open,
    get mode() { return B.mode; },
    state: () => B,
    _spot: spot,                                   // (اختبارات الواجهة)
  };
})();
