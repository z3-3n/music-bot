"use strict";
/* ZEENA KINGDOM — مدينة المملكة على أرض الخريطة (لما تقرّب على مملكة تتوسّع وتشوف مبانيها وناسها).
   رسم بس — كل الأرقام والمنطق بالسيرفر. كله Path على الكانفس (بدون صور) عشان يكون خفيف على الجوال. */
(function (root) {
  // مكان كل مبنى داخل أرض المملكة: u/v من -1 لـ 1 (نص عرض الأرض)، v = خط الأرض (باب المبنى)، w = العرض
  const SLOTS = {
    house: { u: -0.6, v: -0.4, w: 0.54, h: 0.46 },
    mine: { u: 0.6, v: -0.4, w: 0.5, h: 0.42 },
    castle: { u: 0, v: 0.12, w: 0.6, h: 0.78 },
    barracks: { u: -0.64, v: 0.2, w: 0.46, h: 0.36 },
    academy: { u: 0.66, v: 0.2, w: 0.36, h: 0.52 },
    treasury: { u: -0.27, v: 0.5, w: 0.32, h: 0.3 },
    market: { u: 0.3, v: 0.5, w: 0.36, h: 0.26 },
    sawmill: { u: -0.66, v: 0.88, w: 0.4, h: 0.3 },
    workshop: { u: -0.22, v: 0.88, w: 0.3, h: 0.3 },
    farm: { u: 0.52, v: 0.88, w: 0.6, h: 0.3 },
    defense: { u: 0, v: 0.97, w: 0.3, h: 0.24 },
  };
  const ROADS = [                                        // طرق ترابية بين المباني (نفسها مسارات الناس)
    [[0, 0.14], [0, 0.97]],
    [[-0.66, 0.27], [0.68, 0.27]],
    [[-0.36, 0.27], [-0.36, -0.36], [-0.6, -0.36]],
    [[0.36, 0.27], [0.36, -0.36], [0.6, -0.36]],
    [[-0.66, 0.6], [0.6, 0.6]],
    [[-0.27, 0.5], [-0.27, 0.6]], [[0.3, 0.5], [0.3, 0.6]],
  ];
  const FOREIGN_ROADS = [ROADS[0], [[-0.36, 0.27], [0.36, 0.27]], ROADS[2]];   // مملكة غيري: بس القلعة والبيوت (مبانيها سر)
  // عمّال يشيلون الموارد من المبنى لباب الخزينة (ولو ما فيه خزينة ← لبوابة القلعة)
  const STORE = [[-0.27, 0.6], [-0.27, 0.5]], KEEP = [[0, 0.6], [0, 0.14]];
  const WORKERS = {
    mine: { from: [[0.6, -0.38], [0.36, -0.36], [0.36, 0.27], [0, 0.27]], via: [[0, 0.6]], load: "stone" },
    sawmill: { from: [[-0.66, 0.6]], via: [], load: "log" },
    farm: { from: [[0.52, 0.6]], via: [], load: "wheat" },
  };
  const TREES = [[-0.88, -0.88], [-0.8, -0.1], [0.9, -0.86], [0.88, -0.12], [-0.9, 0.48], [0.9, 0.42], [-0.1, -0.86],
    [0.14, -0.9], [-0.45, 0.94], [0.16, 0.74]];
  const DARK = "#2a2118";

  function draw(ctx, o) {
    const z = o.half, X = (u) => o.cx + u * z, Y = (v) => o.cy + v * z, t = o.t || 0, lw = Math.max(1, z * 0.008);
    const own = !!o.buildings, B = o.buildings || {}, hits = [];
    const lvl = (k) => (own ? B[k] || 0 : 0);
    const castle = own ? B.castle || o.castle || 1 : o.castle || 1;
    const busy = new Map((o.queue || []).map((q) => [q.kind, q]));
    ctx.save();
    ctx.lineJoin = "round"; ctx.lineCap = "round";
    // الأرض: عشب + ساحة القلعة
    ctx.fillStyle = "#8cbc68"; ctx.fillRect(X(-1), Y(-1), 2 * z, 2 * z);
    ctx.fillStyle = "rgba(255,255,255,.06)";
    for (let i = 0; i < 18; i++) { const a = (i * 97) % 200 / 100 - 1, b = (i * 61) % 200 / 100 - 1; ctx.beginPath(); ctx.ellipse(X(a), Y(b), z * 0.12, z * 0.05, 0, 0, 7); ctx.fill(); }
    ctx.fillStyle = "#d6c08f"; ctx.beginPath(); ctx.ellipse(X(0), Y(0.18), z * 0.42, z * 0.14, 0, 0, 7); ctx.fill();
    // الطرق
    for (const [width, color] of [[0.085, "#a88a5c"], [0.06, "#d2b582"]]) {
      ctx.strokeStyle = color; ctx.lineWidth = z * width;
      for (const r of own ? ROADS : FOREIGN_ROADS) { ctx.beginPath(); r.forEach(([u, v], i) => (i ? ctx.lineTo(X(u), Y(v)) : ctx.moveTo(X(u), Y(v)))); ctx.stroke(); }
    }
    walls(ctx, X, Y, z, lw, own ? lvl("defense") : Math.min(10, castle - 1), o.color, false);
    for (const [u, v] of TREES) tree(ctx, X(u), Y(v), z * 0.07, lw);
    // المباني (من ورا لقدّام)
    const kinds = own ? Object.keys(SLOTS).filter((k) => k !== "defense") : ["castle", "house"];
    kinds.sort((a, b) => SLOTS[a].v - SLOTS[b].v);
    for (const kind of kinds) {
      const sl = SLOTS[kind], bx = X(sl.u), by = Y(sl.v), W = sl.w * z, H = sl.h * z;
      const level = kind === "castle" ? castle : own ? lvl(kind) : Math.min(11, castle);
      const box = { kind, x0: bx - W / 2, y0: by - H, x1: bx + W / 2, y1: by + z * 0.04 };
      if (own) hits.push(box);
      if (!level) { plot(ctx, box, z, lw, o, kind, busy.has(kind), t); continue; }
      if (kind === "castle") o.drawCastle(ctx, bx, by, W, o.color, o.castleStage(level), o.emblem);
      else PAINT[kind](ctx, bx, by, W, H, level, o.color, t, lw);
      if (busy.has(kind)) scaffold(ctx, box, z, lw, busy.get(kind), o.now, t);
    }
    // الناس: عمّال يشيلون الموارد، جنود يمشون ويتدربون، حرّاس على السور، وناس بالسوق
    if (z >= 60) people(ctx, X, Y, z, own, B, castle, o, t);
    walls(ctx, X, Y, z, lw, own ? lvl("defense") : Math.min(10, castle - 1), o.color, true);   // البوابة والسور الأمامي
    if (own) {
      const g = SLOTS.defense, W = g.w * z;
      hits.push({ kind: "defense", x0: X(g.u) - W / 2, y0: Y(g.v) - g.h * z, x1: X(g.u) + W / 2, y1: Y(g.v) + z * 0.04 });
      if (busy.has("defense") && lvl("defense")) scaffold(ctx, hits[hits.length - 1], z, lw, busy.get("defense"), o.now, t);
      if (z >= 120) labels(ctx, hits, z, o, lvl);
    }
    ctx.restore();
    return hits;
  }

  /* ─── أدوات رسم ─── */
  function poly(ctx, pts, fill, lw) {
    ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y))); ctx.closePath();
    ctx.fillStyle = fill; ctx.fill(); if (lw) { ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke(); }
  }
  function rect(ctx, x, y, w, h, fill, lw) { ctx.fillStyle = fill; ctx.fillRect(x, y, w, h); if (lw) { ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.strokeRect(x, y, w, h); } }
  function shadow(ctx, x, y, w) { ctx.fillStyle = "rgba(0,0,0,.22)"; ctx.beginPath(); ctx.ellipse(x, y, w * 0.55, w * 0.09, 0, 0, 7); ctx.fill(); }
  function tree(ctx, x, y, r, lw) {
    shadow(ctx, x, y, r * 1.6); rect(ctx, x - r * 0.15, y - r * 0.9, r * 0.3, r * 0.9, "#6b4a2b");
    ctx.fillStyle = "#3f7d3b"; ctx.beginPath(); ctx.arc(x, y - r * 1.3, r * 0.75, 0, 7); ctx.fill(); ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke();
    ctx.fillStyle = "#58a04e"; ctx.beginPath(); ctx.arc(x - r * 0.2, y - r * 1.45, r * 0.35, 0, 7); ctx.fill();
  }
  const stageOf = (level) => (level >= 10 ? 3 : level >= 5 ? 2 : 1);

  /* السور: 0 = سياج خشب، 1+ = حجر، 5+ = أبراج، 10+ = أبراج بسقوف بلون المملكة */
  function walls(ctx, X, Y, z, lw, level, color, front) {
    const e = 0.95, th = z * (level >= 5 ? 0.05 : 0.038);
    const run = (u0, v0, u1, v1) => {
      const x0 = X(u0), y0 = Y(v0), x1 = X(u1), y1 = Y(v1);
      if (!level) {                                     // سياج خشب
        const n = Math.max(4, Math.round(Math.hypot(x1 - x0, y1 - y0) / (z * 0.05)));
        ctx.strokeStyle = "#7a5230"; ctx.lineWidth = Math.max(1, z * 0.018);
        for (let i = 0; i <= n; i++) { const x = x0 + (x1 - x0) * i / n, y = y0 + (y1 - y0) * i / n; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x, y - z * 0.05); ctx.stroke(); }
        ctx.beginPath(); ctx.moveTo(x0, y0 - z * 0.025); ctx.lineTo(x1, y1 - z * 0.025); ctx.stroke();
        return;
      }
      ctx.strokeStyle = DARK; ctx.lineWidth = th + lw * 2; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
      ctx.strokeStyle = level >= 5 ? "#b8a68a" : "#c4b497"; ctx.lineWidth = th; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
    };
    const tower = (u, v) => {
      if (level < 5) return;
      const x = X(u), y = Y(v), r = z * 0.07;
      rect(ctx, x - r, y - r * 2.2, r * 2, r * 2.4, "#c9b898", lw);
      if (level >= 10) poly(ctx, [[x - r * 1.2, y - r * 2.2], [x, y - r * 3.8], [x + r * 1.2, y - r * 2.2]], color, lw);
      else { ctx.fillStyle = "#9c8b74"; for (const dx of [-1, -0.2, 0.6]) ctx.fillRect(x + dx * r, y - r * 2.55, r * 0.45, r * 0.35); }
    };
    if (!front) {
      run(-e, -e, e, -e); run(-e, -e, -e, e); run(e, -e, e, e);
      tower(-e, -e); tower(e, -e);
    } else {
      run(-e, e, -0.12, e); run(0.12, e, e, e);
      tower(-e, e); tower(e, e);
      const gx = X(0), gy = Y(e), gw = z * 0.24, gh = z * (level >= 5 ? 0.2 : level ? 0.15 : 0.11);   // البوابة
      if (!level) { ctx.strokeStyle = "#7a5230"; ctx.lineWidth = Math.max(1.5, z * 0.022); ctx.beginPath(); ctx.moveTo(gx - gw / 2, gy); ctx.lineTo(gx - gw / 2, gy - gh); ctx.lineTo(gx + gw / 2, gy - gh); ctx.lineTo(gx + gw / 2, gy); ctx.stroke(); return; }
      rect(ctx, gx - gw / 2, gy - gh, gw * 0.3, gh, "#c9b898", lw); rect(ctx, gx + gw * 0.2, gy - gh, gw * 0.3, gh, "#c9b898", lw);
      rect(ctx, gx - gw * 0.2, gy - gh, gw * 0.4, gh * 0.35, "#b5a385", lw);
      ctx.fillStyle = "#3b2714"; ctx.beginPath(); ctx.moveTo(gx - gw * 0.2, gy); ctx.lineTo(gx - gw * 0.2, gy - gh * 0.5); ctx.arc(gx, gy - gh * 0.5, gw * 0.2, Math.PI, 0); ctx.lineTo(gx + gw * 0.2, gy); ctx.fill();
      if (level >= 10) for (const dx of [-0.35, 0.35]) poly(ctx, [[gx + dx * gw - gw * 0.2, gy - gh], [gx + dx * gw, gy - gh - gw * 0.4], [gx + dx * gw + gw * 0.2, gy - gh]], color, lw);
    }
  }

  /* أرض فاضية (مبنى ما انبنى): مخطط متقطع + شعار المبنى + «＋» أو «🔒 قلعة N» */
  function plot(ctx, b, z, lw, o, kind, building, t) {
    ctx.fillStyle = "rgba(60,40,20,.18)"; ctx.fillRect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0);
    ctx.setLineDash([z * 0.03, z * 0.02]); ctx.strokeStyle = "rgba(255,255,255,.75)"; ctx.lineWidth = lw;
    ctx.strokeRect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0); ctx.setLineDash([]);
    if (building) { scaffold(ctx, b, z, lw, (o.queue || []).find((q) => q.kind === kind), o.now, t); return; }
    if (z < 90) return;
    const need = (o.locks || {})[kind] || 0, locked = need > (o.buildings.castle || 1);
    ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.font = `${Math.floor(z * 0.09)}px sans-serif`;
    ctx.globalAlpha = locked ? 0.55 : 0.9; ctx.fillText((o.emoji || {})[kind] || "", (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2 - z * 0.03);
    ctx.globalAlpha = 1; ctx.font = `bold ${Math.floor(z * 0.055)}px sans-serif`; ctx.fillStyle = "#fff";
    ctx.fillText(locked ? `🔒 قلعة ${need}` : "＋ ابنِ", (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2 + z * 0.07);
  }
  /* سقالة البناء + مطرقة + شريط التقدم */
  function scaffold(ctx, b, z, lw, q, now, t) {
    const w = b.x1 - b.x0, h = b.y1 - b.y0;
    ctx.strokeStyle = "#8a5a2b"; ctx.lineWidth = Math.max(1, z * 0.012);
    ctx.beginPath();
    for (let i = 0; i <= 3; i++) { ctx.moveTo(b.x0 + w * i / 3, b.y1); ctx.lineTo(b.x0 + w * i / 3, b.y0 + h * 0.2); }
    for (let j = 1; j <= 3; j++) { ctx.moveTo(b.x0, b.y1 - h * 0.27 * j); ctx.lineTo(b.x1, b.y1 - h * 0.27 * j); }
    ctx.moveTo(b.x0, b.y1); ctx.lineTo(b.x1, b.y0 + h * 0.2); ctx.stroke();
    ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.font = `${Math.floor(z * 0.08)}px sans-serif`;
    ctx.fillText("🔨", b.x1 - w * 0.15, b.y0 + h * 0.15 + Math.sin(t * 8) * z * 0.015);
    if (q && q.finish && q.started && q.finish > q.started) {
      const p = Math.max(0, Math.min(1, ((now || 0) - q.started) / (q.finish - q.started)));
      rect(ctx, b.x0, b.y0 - z * 0.05, w, z * 0.03, "#0008"); rect(ctx, b.x0, b.y0 - z * 0.05, w * p, z * 0.03, "#f2c14e");
    }
  }
  function labels(ctx, hits, z, o, lvl) {
    ctx.font = `bold ${Math.floor(z * 0.05)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    for (const h of hits) {
      const level = h.kind === "castle" ? o.buildings.castle || 1 : lvl(h.kind);
      if (!level) continue;
      const text = `${(o.emoji || {})[h.kind] || ""} ${level}`, x = (h.x0 + h.x1) / 2, y = h.y1 + z * 0.035, w = text.length * z * 0.032 + z * 0.05;
      ctx.fillStyle = "#1c1712cc"; ctx.beginPath(); ctx.roundRect ? ctx.roundRect(x - w / 2, y - z * 0.03, w, z * 0.06, z * 0.03) : ctx.rect(x - w / 2, y - z * 0.03, w, z * 0.06); ctx.fill();
      ctx.fillStyle = "#f7e2a8"; ctx.fillText(text, x, y);
    }
  }

  /* ─── المباني (شكلها يتغير مع المستوى: 1–4، 5–9، 10+) ─── */
  const PAINT = {
    house(ctx, bx, by, W, H, level, color, t, lw) {     // عدد البيوت يزيد مع المستوى (لين 6)
      const n = Math.min(6, 1 + Math.floor((level - 1) / 2)), order = [[0, 1], [-1, 1], [1, 1], [0, 0], [-1, 0], [1, 0]].slice(0, n);
      order.sort((a, b) => a[1] - b[1]);
      const roof = level >= 10 ? "#5d6b80" : level >= 5 ? "#9b3f2f" : "#b5523b";
      for (const [c, r] of order) {
        const hw = W * 0.28, x = bx + c * W * 0.33, y = by - (1 - r) * H * 0.5, bh = hw * (level >= 5 ? 0.75 : 0.6);
        shadow(ctx, x, y, hw);
        rect(ctx, x - hw / 2, y - bh, hw, bh, level >= 10 ? "#e9e2d3" : "#e8d5b0", lw);
        poly(ctx, [[x - hw * 0.6, y - bh], [x, y - bh - hw * 0.5], [x + hw * 0.6, y - bh]], roof, lw);
        rect(ctx, x - hw * 0.1, y - bh * 0.45, hw * 0.2, bh * 0.45, "#5a3a1e");
        ctx.fillStyle = "#ffe08a"; ctx.fillRect(x + hw * 0.18, y - bh * 0.75, hw * 0.16, hw * 0.14); ctx.fillRect(x - hw * 0.34, y - bh * 0.75, hw * 0.16, hw * 0.14);
        rect(ctx, x + hw * 0.22, y - bh - hw * 0.42, hw * 0.12, hw * 0.25, "#8d7b66", lw);   // مدخنة + دخان خفيف
        const p = (t * 0.25 + c * 0.3 + r * 0.5) % 1; ctx.fillStyle = `rgba(230,230,230,${0.4 * (1 - p)})`;
        ctx.beginPath(); ctx.arc(x + hw * 0.28, y - bh - hw * 0.5 - p * hw * 0.6, hw * (0.06 + 0.08 * p), 0, 7); ctx.fill();
      }
    },
    mine(ctx, bx, by, W, H, level, color, t, lw) {     // جبل صخر + مدخل + سكة وعربة رايحة جاية
      const st = stageOf(level);
      if (st >= 2) poly(ctx, [[bx - W * 0.1, by - H * 0.3], [bx + W * 0.15, by - H * 0.95], [bx + W * 0.5, by - H * 0.3]], "#766d64", lw);
      poly(ctx, [[bx - W / 2, by], [bx - W * 0.3, by - H * 0.6], [bx - W * 0.05, by - H * 0.8], [bx + W * 0.22, by - H * 0.62], [bx + W / 2, by]], "#8a8178", lw);
      ctx.strokeStyle = "#6c645c"; ctx.lineWidth = lw; ctx.beginPath(); ctx.moveTo(bx - W * 0.05, by - H * 0.8); ctx.lineTo(bx - W * 0.12, by - H * 0.3); ctx.moveTo(bx + W * 0.22, by - H * 0.62); ctx.lineTo(bx + W * 0.1, by - H * 0.25); ctx.stroke();
      const ores = st >= 3 ? ["#e8c14a", "#c9d2da", "#a56cc9"] : ["#c9d2da", "#d8d0c4"];
      for (let i = 0; i < 6; i++) { ctx.fillStyle = ores[i % ores.length]; ctx.beginPath(); ctx.arc(bx + (((i * 37) % 70) / 100 - 0.38) * W, by - H * (0.15 + ((i * 23) % 40) / 100), W * 0.022, 0, 7); ctx.fill(); }
      ctx.fillStyle = "#1d1611"; ctx.beginPath(); ctx.moveTo(bx - W * 0.25, by); ctx.lineTo(bx - W * 0.25, by - H * 0.22); ctx.arc(bx - W * 0.15, by - H * 0.22, W * 0.1, Math.PI, 0); ctx.lineTo(bx - W * 0.05, by); ctx.fill();
      ctx.strokeStyle = "#7a5230"; ctx.lineWidth = Math.max(1, W * 0.03); ctx.beginPath(); ctx.moveTo(bx - W * 0.27, by); ctx.lineTo(bx - W * 0.27, by - H * 0.27); ctx.lineTo(bx - W * 0.03, by - H * 0.27); ctx.lineTo(bx - W * 0.03, by); ctx.stroke();
      ctx.strokeStyle = "#5b524a"; ctx.lineWidth = lw; ctx.beginPath(); ctx.moveTo(bx - W * 0.15, by + W * 0.02); ctx.lineTo(bx + W * 0.45, by + W * 0.02); ctx.moveTo(bx - W * 0.15, by + W * 0.06); ctx.lineTo(bx + W * 0.45, by + W * 0.06); ctx.stroke();
      const cx = bx - W * 0.08 + (0.5 - 0.5 * Math.cos(t * 0.9)) * W * 0.42;
      poly(ctx, [[cx - W * 0.07, by - W * 0.04], [cx + W * 0.07, by - W * 0.04], [cx + W * 0.055, by + W * 0.03], [cx - W * 0.055, by + W * 0.03]], "#6b4a2b", lw);
      ctx.fillStyle = "#9aa4ae"; ctx.beginPath(); ctx.arc(cx, by - W * 0.05, W * 0.045, Math.PI, 0); ctx.fill();
    },
    barracks(ctx, bx, by, W, H, level, color, t, lw) { // مبنى طويل + رايات + ساحة تدريب قدّامه
      const st = stageOf(level), bh = H * (st >= 2 ? 0.62 : 0.48);
      shadow(ctx, bx, by, W);
      rect(ctx, bx - W / 2, by - bh, W, bh, st >= 2 ? "#c4b497" : "#b9946a", lw);
      if (st >= 2) { ctx.strokeStyle = "#8f7f66"; ctx.lineWidth = lw; ctx.beginPath(); ctx.moveTo(bx - W / 2, by - bh * 0.5); ctx.lineTo(bx + W / 2, by - bh * 0.5); ctx.stroke(); }
      poly(ctx, [[bx - W * 0.55, by - bh], [bx - W * 0.45, by - bh - H * 0.18], [bx + W * 0.45, by - bh - H * 0.18], [bx + W * 0.55, by - bh]], "#7c4e2e", lw);
      if (st >= 3) for (const dx of [-0.5, 0.5]) { rect(ctx, bx + dx * W - W * 0.07, by - bh - H * 0.32, W * 0.14, bh + H * 0.32, "#c9b898", lw); poly(ctx, [[bx + dx * W - W * 0.09, by - bh - H * 0.32], [bx + dx * W, by - bh - H * 0.55], [bx + dx * W + W * 0.09, by - bh - H * 0.32]], color, lw); }
      rect(ctx, bx - W * 0.08, by - bh * 0.55, W * 0.16, bh * 0.55, "#3b2714");
      for (const dx of [-0.3, 0.3]) {                    // رايات بلون المملكة ترفرف
        const x = bx + dx * W, top = by - bh - H * 0.45, wave = Math.sin(t * 4 + dx * 5) * W * 0.015;
        ctx.strokeStyle = DARK; ctx.lineWidth = lw; ctx.beginPath(); ctx.moveTo(x, by - bh - H * 0.14); ctx.lineTo(x, top); ctx.stroke();
        poly(ctx, [[x, top], [x + W * 0.13, top + H * 0.04 + wave], [x, top + H * 0.12]], color, lw);
      }
      ctx.strokeStyle = "#5a5a5a"; ctx.lineWidth = Math.max(1, lw);   // رف رماح
      for (let i = 0; i < 4; i++) { const x = bx + W * 0.36 + i * W * 0.035; ctx.beginPath(); ctx.moveTo(x, by); ctx.lineTo(x, by - bh * 0.8); ctx.stroke(); }
    },
    academy(ctx, bx, by, W, H, level, color, t, lw) {  // برج بقبة زرقا ونوافذ تلمع
      const st = stageOf(level), tw = W * 0.42, th = H * 0.72;
      shadow(ctx, bx, by, W);
      rect(ctx, bx - W / 2, by - H * 0.3, W, H * 0.3, "#d9d2c3", lw);
      if (st >= 3) { rect(ctx, bx + W * 0.2, by - th * 0.8, tw * 0.6, th * 0.8, "#e4ddcf", lw); ctx.fillStyle = "#4f7fc9"; ctx.beginPath(); ctx.arc(bx + W * 0.2 + tw * 0.3, by - th * 0.8, tw * 0.3, Math.PI, 0); ctx.fill(); ctx.stroke(); }
      rect(ctx, bx - tw / 2, by - th, tw, th, "#e4ddcf", lw);
      ctx.fillStyle = "#4f7fc9"; ctx.beginPath(); ctx.arc(bx, by - th, tw * 0.55, Math.PI, 0); ctx.closePath(); ctx.fill(); ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke();
      ctx.strokeStyle = "#e6b85c"; ctx.lineWidth = Math.max(1, W * 0.025); ctx.beginPath(); ctx.moveTo(bx, by - th - tw * 0.55); ctx.lineTo(bx, by - th - tw * 0.85); ctx.stroke();
      ctx.fillStyle = `rgba(255,226,140,${0.55 + 0.45 * Math.sin(t * 2)})`;
      for (let i = 0; i < (st >= 2 ? 3 : 2); i++) ctx.fillRect(bx - tw * 0.15, by - th * (0.35 + i * 0.22), tw * 0.3, th * 0.1);
      rect(ctx, bx - W * 0.07, by - H * 0.16, W * 0.14, H * 0.16, "#3b2714");
      if (st >= 2) { ctx.fillStyle = `rgba(255,255,255,${0.5 + 0.5 * Math.sin(t * 3)})`; ctx.font = `${Math.floor(W * 0.14)}px sans-serif`; ctx.textAlign = "center"; ctx.fillText("✦", bx - W * 0.35, by - th * 0.9); }
    },
    treasury(ctx, bx, by, W, H, level, color, t, lw) { // مخزن حجري بأعمدة + صناديق وأكياس
      const st = stageOf(level), bh = H * 0.62;
      shadow(ctx, bx, by, W);
      rect(ctx, bx - W * 0.42, by - bh, W * 0.84, bh, "#cdbb9e", lw);
      ctx.strokeStyle = "#a8957a"; ctx.lineWidth = Math.max(1, W * 0.025);
      for (const dx of [-0.3, -0.1, 0.1, 0.3]) { ctx.beginPath(); ctx.moveTo(bx + dx * W, by - bh * 0.95); ctx.lineTo(bx + dx * W, by); ctx.stroke(); }
      if (st >= 2) { ctx.fillStyle = "#e6b85c"; ctx.beginPath(); ctx.arc(bx, by - bh, W * 0.25, Math.PI, 0); ctx.fill(); ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke(); }
      poly(ctx, [[bx - W * 0.48, by - bh], [bx, by - bh - H * 0.3], [bx + W * 0.48, by - bh]], "#8d6b4a", lw);
      ctx.fillStyle = "#f2c14e"; ctx.beginPath(); ctx.arc(bx, by - bh - H * 0.12, W * 0.06, 0, 7); ctx.fill(); ctx.stroke();
      rect(ctx, bx - W * 0.08, by - bh * 0.5, W * 0.16, bh * 0.5, "#3b2714");
      const crates = st >= 3 ? 3 : st;
      for (let i = 0; i < crates; i++) { const x = bx + W * 0.42 + (i % 2) * W * 0.12, y = by - Math.floor(i / 2) * W * 0.12; rect(ctx, x, y - W * 0.12, W * 0.12, W * 0.12, "#a5763f", lw); ctx.beginPath(); ctx.moveTo(x, y - W * 0.12); ctx.lineTo(x + W * 0.12, y); ctx.stroke(); }
      ctx.fillStyle = "#d8c49a"; for (let i = 0; i < 2; i++) { ctx.beginPath(); ctx.ellipse(bx - W * 0.5 + i * W * 0.1, by - W * 0.05, W * 0.05, W * 0.06, 0, 0, 7); ctx.fill(); ctx.stroke(); }
    },
    market(ctx, bx, by, W, H, level, color, t, lw) {   // بسطات بمظلات مخططة وبضاعة
      const n = Math.min(4, 2 + Math.floor((level - 1) / 4)), sw = W / n * 0.9;
      const goods = ["#e05a47", "#f2c14e", "#7fbf5a", "#b07cd9", "#f29b4e"];
      for (let i = 0; i < n; i++) {
        const x = bx - W / 2 + (i + 0.5) * (W / n), y = by - (i % 2) * H * 0.1;
        shadow(ctx, x, y, sw);
        ctx.strokeStyle = DARK; ctx.lineWidth = lw; ctx.beginPath(); ctx.moveTo(x - sw * 0.42, y); ctx.lineTo(x - sw * 0.42, y - H * 0.75); ctx.moveTo(x + sw * 0.42, y); ctx.lineTo(x + sw * 0.42, y - H * 0.75); ctx.stroke();
        rect(ctx, x - sw * 0.45, y - H * 0.3, sw * 0.9, H * 0.3, "#9b6b3d", lw);
        for (let g = 0; g < 3; g++) { ctx.fillStyle = goods[(i + g) % goods.length]; ctx.beginPath(); ctx.arc(x - sw * 0.25 + g * sw * 0.25, y - H * 0.34, sw * 0.08, 0, 7); ctx.fill(); }
        const a = [[x - sw * 0.55, y - H * 0.7], [x - sw * 0.4, y - H * 0.95], [x + sw * 0.4, y - H * 0.95], [x + sw * 0.55, y - H * 0.7]];
        poly(ctx, a, i % 2 ? color : "#c8433a", lw);
        ctx.fillStyle = "#f4efe4";
        for (let sIdx = 0; sIdx < 4; sIdx += 2) { const x0 = x - sw * 0.55 + sIdx * sw * 0.275, x1 = x0 + sw * 0.275; ctx.beginPath(); ctx.moveTo(x0, y - H * 0.7); ctx.lineTo(x0 + sw * 0.04, y - H * 0.95); ctx.lineTo(x1 + sw * 0.04, y - H * 0.95); ctx.lineTo(x1, y - H * 0.7); ctx.fill(); }
      }
    },
    sawmill(ctx, bx, by, W, H, level, color, t, lw) {  // كوخ خشب + منشار يدور + كومة جذوع
      const st = stageOf(level), sx = bx - W * 0.1;
      shadow(ctx, bx, by, W);
      rect(ctx, sx - W * 0.3, by - H * 0.55, W * 0.6, H * 0.55, "#9b6b3d", lw);
      ctx.strokeStyle = "#7a5230"; ctx.lineWidth = lw; for (let i = 1; i < 4; i++) { ctx.beginPath(); ctx.moveTo(sx - W * 0.3, by - H * 0.55 * i / 4); ctx.lineTo(sx + W * 0.3, by - H * 0.55 * i / 4); ctx.stroke(); }
      poly(ctx, [[sx - W * 0.36, by - H * 0.55], [sx - W * 0.2, by - H * 0.85], [sx + W * 0.36, by - H * 0.85], [sx + W * 0.36, by - H * 0.55]], "#5d3b22", lw);
      const r = W * (st >= 2 ? 0.13 : 0.1), cx = sx + W * 0.38, cy = by - H * 0.32;   // المنشار الدوّار
      ctx.save(); ctx.translate(cx, cy); ctx.rotate(t * 5);
      ctx.fillStyle = "#c9d2da"; ctx.beginPath();
      for (let i = 0; i < 16; i++) { const a = i * Math.PI / 8, rr = i % 2 ? r : r * 1.18; ctx.lineTo(Math.cos(a) * rr, Math.sin(a) * rr); }
      ctx.closePath(); ctx.fill(); ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke();
      ctx.fillStyle = "#555"; ctx.beginPath(); ctx.arc(0, 0, r * 0.25, 0, 7); ctx.fill(); ctx.restore();
      const logs = st >= 3 ? 6 : st >= 2 ? 3 : 1, rows = [[0, 0], [1, 0], [2, 0], [0.5, 1], [1.5, 1], [1, 2]];
      for (let i = 0; i < logs; i++) {
        const [c, rr] = rows[i], x = bx - W * 0.5 + c * W * 0.1, y = by - W * 0.05 - rr * W * 0.085;
        ctx.fillStyle = "#b07a45"; ctx.beginPath(); ctx.arc(x, y, W * 0.05, 0, 7); ctx.fill(); ctx.lineWidth = lw; ctx.strokeStyle = DARK; ctx.stroke();
        ctx.strokeStyle = "#7a5230"; ctx.beginPath(); ctx.arc(x, y, W * 0.022, 0, 7); ctx.stroke();
      }
    },
    workshop(ctx, bx, by, W, H, level, color, t, lw) { // معمل أسلحة: مدخنة بدخان، فرن يلمع، سندان بشرار، سيوف معلّقة
      const st = stageOf(level), bw = W * 0.8, bh = H * 0.42;
      shadow(ctx, bx, by, W);
      const chx = bx + bw * 0.25, chTop = by - bh - H * (st >= 2 ? 0.5 : 0.38);
      rect(ctx, chx - W * 0.06, chTop, W * 0.12, by - bh - chTop + 2, "#7d6f63", lw);
      for (let i = 0; i < 4; i++) {
        const p = (t * 0.35 + i / 4) % 1; ctx.fillStyle = `rgba(120,120,120,${0.55 * (1 - p)})`;
        ctx.beginPath(); ctx.arc(chx + Math.sin(p * 6 + i) * W * 0.06, chTop - p * H * 0.6, W * (0.05 + 0.1 * p), 0, 7); ctx.fill();
      }
      rect(ctx, bx - bw / 2, by - bh, bw, bh, st >= 3 ? "#7f7368" : "#8c7f72", lw);
      poly(ctx, [[bx - bw * 0.56, by - bh], [bx - bw * 0.4, by - bh - H * 0.14], [bx + bw * 0.56, by - bh - H * 0.14], [bx + bw * 0.56, by - bh]], "#3f3328", lw);
      const glow = 0.6 + 0.4 * Math.sin(t * 6);
      ctx.fillStyle = `rgba(255,${Math.floor(120 + 60 * glow)},40,${0.7 + 0.3 * glow})`;
      ctx.beginPath(); ctx.moveTo(bx - bw * 0.3, by); ctx.lineTo(bx - bw * 0.3, by - bh * 0.45); ctx.arc(bx - bw * 0.15, by - bh * 0.45, bw * 0.15, Math.PI, 0); ctx.lineTo(bx, by); ctx.fill();
      const ax = bx + bw * 0.62, ay = by - W * 0.08;                     // السندان + شرار
      poly(ctx, [[ax - W * 0.1, ay], [ax + W * 0.1, ay], [ax + W * 0.06, ay + W * 0.04], [ax + W * 0.03, ay + W * 0.04], [ax + W * 0.03, ay + W * 0.08], [ax - W * 0.05, ay + W * 0.08], [ax - W * 0.05, ay + W * 0.04], [ax - W * 0.1, ay + W * 0.03]], "#3a3a3a", lw);
      for (let i = 0; i < 6; i++) {
        const p = (t * 1.6 + i * 0.17) % 1, a = 0.5 + i * 0.4;
        ctx.fillStyle = `rgba(255,220,90,${1 - p})`; ctx.beginPath(); ctx.arc(ax + Math.cos(a) * p * W * 0.22, ay - Math.sin(a) * p * W * 0.22 + p * p * W * 0.16, W * 0.015, 0, 7); ctx.fill();
      }
      ctx.strokeStyle = "#cfd6dc"; ctx.lineWidth = Math.max(1, W * 0.02);          // سيوف معلّقة على الجدار
      for (let i = 0; i < (st >= 2 ? 3 : 2); i++) { const x = bx + bw * 0.12 + i * bw * 0.1; ctx.beginPath(); ctx.moveTo(x, by - bh * 0.85); ctx.lineTo(x, by - bh * 0.3); ctx.stroke(); ctx.beginPath(); ctx.moveTo(x - W * 0.025, by - bh * 0.72); ctx.lineTo(x + W * 0.025, by - bh * 0.72); ctx.stroke(); }
    },
    farm(ctx, bx, by, W, H, level, color, t, lw) {     // حقول بخطوط زرع (تصفرّ مع المستوى) + حظيرة + طاحونة هوا
      const st = stageOf(level), plots = st, fw = W * 0.72 / plots, x0 = bx - W * 0.22;
      for (let p = 0; p < plots; p++) {
        const x = x0 + p * fw, y = by - H * 0.75;
        rect(ctx, x, y, fw * 0.94, H * 0.75, "#8a6a3d", lw);
        ctx.strokeStyle = st >= 2 && p % 2 === 0 ? "#e0c35a" : "#9cc256"; ctx.lineWidth = Math.max(1, H * 0.06);
        for (let r = 1; r < 5; r++) { ctx.beginPath(); ctx.moveTo(x + fw * 0.06, y + H * 0.75 * r / 5); ctx.lineTo(x + fw * 0.88, y + H * 0.75 * r / 5 + Math.sin(t * 2 + r + p) * H * 0.01); ctx.stroke(); }
      }
      const rx = bx - W * 0.38;                                          // حظيرة حمرا
      shadow(ctx, rx, by, W * 0.24);
      rect(ctx, rx - W * 0.1, by - H * 0.55, W * 0.2, H * 0.55, "#b0412f", lw);
      poly(ctx, [[rx - W * 0.13, by - H * 0.55], [rx, by - H * 0.95], [rx + W * 0.13, by - H * 0.55]], "#7a2b20", lw);
      rect(ctx, rx - W * 0.04, by - H * 0.3, W * 0.08, H * 0.3, "#f4efe4", lw);
      if (st >= 2) {                                                     // طاحونة هوا تدور
        const mx = bx + W * 0.47, my = by - H * 1.05;
        poly(ctx, [[mx - W * 0.05, by], [mx - W * 0.03, my], [mx + W * 0.03, my], [mx + W * 0.05, by]], "#d9cbb0", lw);
        ctx.save(); ctx.translate(mx, my); ctx.rotate(t * 1.2); ctx.fillStyle = "#f4efe4"; ctx.strokeStyle = DARK; ctx.lineWidth = lw;
        for (let i = 0; i < 4; i++) { ctx.rotate(Math.PI / 2); ctx.fillRect(-W * 0.015, 0, W * 0.03, W * 0.2); ctx.strokeRect(-W * 0.015, 0, W * 0.03, W * 0.2); }
        ctx.restore();
      }
    },
  };

  /* ─── الناس ─── */
  function along(pts, d) {
    for (let i = 1; i < pts.length; i++) {
      const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], len = Math.hypot(x1 - x0, y1 - y0);
      if (d <= len || i === pts.length - 1) { const f = len ? Math.min(1, d / len) : 0; return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f]; }
      d -= len;
    }
    return pts[0];
  }
  const pathLen = (pts) => pts.slice(1).reduce((a, p, i) => a + Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]), 0);
  function person(ctx, x, y, h, kind, phase, t, color, load) {
    const swing = Math.sin(t * 8 + phase) * h * 0.12, lw = Math.max(1, h * 0.1);
    ctx.strokeStyle = "#2a2118"; ctx.lineWidth = lw;
    ctx.beginPath(); ctx.moveTo(x, y - h * 0.38); ctx.lineTo(x - h * 0.09 + swing, y); ctx.moveTo(x, y - h * 0.38); ctx.lineTo(x + h * 0.09 - swing, y); ctx.stroke();
    ctx.fillStyle = kind === "soldier" ? color : kind === "guard" ? "#8a8f96" : ["#8d5a34", "#4f6f9c", "#7a8c3a"][Math.abs(Math.round(phase)) % 3];
    ctx.fillRect(x - h * 0.14, y - h * 0.76, h * 0.28, h * 0.42); ctx.lineWidth = Math.max(0.5, lw * 0.5); ctx.strokeRect(x - h * 0.14, y - h * 0.76, h * 0.28, h * 0.42);
    ctx.fillStyle = "#e0b48a"; ctx.beginPath(); ctx.arc(x, y - h * 0.88, h * 0.13, 0, 7); ctx.fill();
    if (kind !== "worker") {                             // خوذة + رمح
      ctx.fillStyle = "#9aa4ae"; ctx.beginPath(); ctx.arc(x, y - h * 0.9, h * 0.14, Math.PI, 0); ctx.fill();
      ctx.strokeStyle = "#6b4a2b"; ctx.lineWidth = lw * 0.8; ctx.beginPath(); ctx.moveTo(x + h * 0.22, y - h * 0.15); ctx.lineTo(x + h * 0.22, y - h * 1.2); ctx.stroke();
      ctx.fillStyle = "#cfd6dc"; ctx.beginPath(); ctx.moveTo(x + h * 0.22, y - h * 1.35); ctx.lineTo(x + h * 0.17, y - h * 1.18); ctx.lineTo(x + h * 0.27, y - h * 1.18); ctx.fill();
    } else if (load) {                                   // اللي يشيله على راسه
      const ly = y - h * 1.08;
      if (load === "log") { ctx.fillStyle = "#b07a45"; ctx.fillRect(x - h * 0.3, ly - h * 0.06, h * 0.6, h * 0.12); }
      else if (load === "stone") { ctx.fillStyle = "#9aa4ae"; ctx.beginPath(); ctx.arc(x, ly, h * 0.13, 0, 7); ctx.fill(); }
      else { ctx.fillStyle = "#e0c35a"; ctx.beginPath(); ctx.ellipse(x, ly, h * 0.12, h * 0.16, 0, 0, 7); ctx.fill(); }
    }
  }
  function people(ctx, X, Y, z, own, B, castle, o, t) {
    const h = z * 0.075, crowd = [], speed = 0.07;
    const walk = (pts, n, kind, load, offset) => {
      const L = pathLen(pts);
      for (let i = 0; i < n; i++) {
        const raw = t * speed + offset + i * (2 * L / n), m = raw % (2 * L), forward = m < L, [u, v] = along(pts, forward ? m : 2 * L - m);
        crowd.push([X(u) + (i % 2 ? 1 : -1) * z * 0.012, Y(v), kind, i + offset * 7, forward ? load : null]);
      }
    };
    const units = o.units || {}, soldiers = Object.values(units).reduce((a, b) => a + b, 0);
    if (own) {
      for (const [kind, w] of Object.entries(WORKERS)) {
        if (!B[kind]) continue;
        const path = B.treasury ? [...w.from, ...w.via, ...STORE] : kind === "mine" ? [...w.from, [0, 0.14]] : [...w.from, ...KEEP];
        walk(path, Math.min(3, Math.ceil(B[kind] / 3)), "worker", w.load, kind.length * 0.37);
      }
      if (soldiers) walk([[-0.64, 0.27], [0, 0.27], [0, 0.93]], Math.min(5, Math.ceil(soldiers / 30)), "soldier", null, 0.2);
      if (B.barracks && soldiers) {                       // تدريب بساحة الثكنات (صفوف تتحرك)
        const n = Math.min(12, Math.ceil(soldiers / 10)), cols = 4;
        for (let i = 0; i < n; i++) {
          const c = i % cols, r = Math.floor(i / cols), step = Math.sin(t * 1.6) * z * 0.02;
          crowd.push([X(-0.86 + c * 0.1) + step, Y(0.36 + r * 0.075), "soldier", i, null, true]);
        }
      }
      if (B.defense) walk([[-0.85, -0.95], [0.85, -0.95]], Math.min(4, Math.ceil(B.defense / 3)), "guard", null, 0.5);
      if (B.market) walk([[0.12, 0.6], [0.5, 0.6]], Math.min(4, 1 + Math.floor(B.market / 3)), "worker", null, 0.9);
    } else {
      walk([[0, 0.27], [0, 0.93]], Math.min(4, 1 + Math.floor(castle / 4)), "soldier", null, 0.3);
      walk([[-0.6, -0.36], [-0.36, -0.36], [-0.36, 0.27], [0.36, 0.27]], 2, "worker", null, 0.1);
    }
    crowd.sort((a, b) => a[1] - b[1]);
    for (const [x, y, kind, phase, load, still] of crowd) person(ctx, x, y, h, kind, phase, still ? 0 : t, o.color, load);
    if (o.stats) o.stats.people = crowd.length;
  }

  root.ZKCity = { draw, SLOTS };
})(window);
