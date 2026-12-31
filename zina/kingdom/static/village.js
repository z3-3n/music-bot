/* مملكة زينا — محرك القرية (Canvas متساوي القياس)
 * يرسم الأرض والمباني (صور webp بنفس الستايل؛ والناقص ينرسم بالكود)، والحركة والمؤثرات،
 * والسحب/التكبير/الضغط. ما يعرف شي عن السيرفر: app.js يعطيه البيانات ويستقبل الضغطات.
 */
(function () {
  "use strict";
  const TW = 64, TH = 32;                 // مربع واحد بإحداثيات العالم
  const GROUND_SCALE = 0.6;               // دقة صورة الأرض المحفوظة (توفير ذاكرة الجوال)
  const MARGIN = 5;                       // مربعات صحراء حول القرية

  function rng(seed) {                    // أرقام ثابتة (نفس الأرض كل مرة)
    let s = seed >>> 0;
    return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
  }
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);

  function spriteName(b) {
    if (b.kind === "castle") return b.level >= 7 ? "castle3" : b.level >= 4 ? "castle2" : "castle1";
    return b.kind;
  }

  function create(canvas, opts) {
    opts = opts || {};
    const ctx = canvas.getContext("2d");
    const G = opts.grid || 32;
    const images = {};
    const cam = { x: 0, y: G * TH / 2, z: 1, vx: 0, vy: 0 };
    let W = 360, H = 640, dpr = 1;
    let items = [], byId = new Map(), sizeOf = opts.sizeOf || (() => 1), nameOf = opts.nameOf || (() => "");
    const sz = (b) => b.size || sizeOf(b.kind);           // (الأنقاض بالمعركة تاخذ حجم المبنى اللي انهدم)
    let selected = null, selectT = 0, ghost = null, hidden = null;
    let serverNow = () => Date.now() / 1000;
    const particles = [], floats = [], rings = [];
    const clouds = [0, 1, 2].map((i) => ({ x: -900 + i * 800, y: 200 + i * 260, r: 260 + i * 60, s: 6 + i * 2 }));
    let ground = null, bg = null, last = performance.now(), running = true, paused = false, frame = 0;

    // ─────────── الصور ───────────
    const base = opts.images || "s/img/";
    for (const name of opts.sprites || []) {              // (من السيرفر: الصور الموجودة بس)
      const img = new Image();
      img.decoding = "async";
      img.onload = () => { images[name] = img; };
      img.onerror = () => { images[name] = null; };
      img.src = base + name + ".webp";
    }
    const ready = (name) => { const im = images[name]; return im && im.complete && im.naturalWidth > 0 ? im : null; };
    const troopImages = {};
    for (const kind of opts.troopSprites || []) {         // صور الجنود (الناقص ينرسم برمزه)
      const img = new Image();
      img.decoding = "async";
      img.onload = () => { troopImages[kind] = img; };
      img.src = base + "troop_" + kind + ".webp";
    }
    let troops = [], armyState = null, siegeState = null;                     // الجنود الجاهزين (يتمشون بالمعسكر) + حالة الطابور/البحث

    // ─────────── الإحداثيات ───────────
    const tileToWorld = (tx, ty) => ({ x: (tx - ty) * TW / 2, y: (tx + ty) * TH / 2 });
    const worldToTile = (wx, wy) => ({ x: (wy / (TH / 2) + wx / (TW / 2)) / 2, y: (wy / (TH / 2) - wx / (TW / 2)) / 2 });
    const toScreen = (wx, wy) => ({ x: (wx - cam.x) * cam.z + W / 2, y: (wy - cam.y) * cam.z + H / 2 });
    const toWorld = (sx, sy) => ({ x: (sx - W / 2) / cam.z + cam.x, y: (sy - H / 2) / cam.z + cam.y });

    function fitZoom() { return clamp(W / ((G + 2) * TW), 0.25, 1.2); }
    function clampCam() {
      const minZ = fitZoom() * 0.9;
      cam.z = clamp(cam.z, minZ, 2.4);
      const halfW = (G + MARGIN) * TW / 2, maxY = (G + MARGIN) * TH, minY = -MARGIN * TH;
      cam.x = clamp(cam.x, -halfW + W / 2 / cam.z * 0.3, halfW - W / 2 / cam.z * 0.3);
      cam.y = clamp(cam.y, minY + H / 2 / cam.z * 0.3, maxY - H / 2 / cam.z * 0.3);
    }

    function resize() {
      const r = canvas.getBoundingClientRect();
      dpr = Math.min(2, window.devicePixelRatio || 1);
      W = Math.max(200, r.width || 360); H = Math.max(200, r.height || 640);
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr); bg = null;
      if (!cam.inited) { cam.z = fitZoom() * 2.3; cam.inited = true; }       // بداية قريبة (الجوال طولي)
      clampCam();
    }

    // ─────────── الأرض (تنرسم مرة) ───────────
    function buildGround() {
      const n = G + MARGIN * 2;
      const c = document.createElement("canvas");
      c.width = Math.round(n * TW * GROUND_SCALE); c.height = Math.round(n * TH * GROUND_SCALE);
      const g = c.getContext("2d");
      g.scale(GROUND_SCALE, GROUND_SCALE);
      g.translate(n * TW / 2, MARGIN * TH);      // (0,0) بالعالم = رأس القرية العلوي
      const r = rng(7);
      const diamond = (tx, ty, s) => {
        const a = tileToWorld(tx, ty), b = tileToWorld(tx + s, ty), d = tileToWorld(tx + s, ty + s), e = tileToWorld(tx, ty + s);
        g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.lineTo(d.x, d.y); g.lineTo(e.x, e.y); g.closePath();
      };
      // الصحراء حول القرية
      diamond(-MARGIN, -MARGIN, n);
      const sand = g.createLinearGradient(0, -MARGIN * TH, 0, (G + MARGIN) * TH);
      if (sand) { sand.addColorStop(0, "#e8c98e"); sand.addColorStop(1, "#d4a865"); g.fillStyle = sand; } else g.fillStyle = "#ddb878";
      g.fill();
      for (let i = 0; i < 260; i++) {             // تموجات رمل
        const tx = -MARGIN + r() * n, ty = -MARGIN + r() * n;
        if (tx > -1 && tx < G + 1 && ty > -1 && ty < G + 1) continue;
        const p = tileToWorld(tx, ty);
        g.fillStyle = r() < 0.5 ? "rgba(255,240,200,0.35)" : "rgba(160,110,50,0.18)";
        g.beginPath(); g.ellipse(p.x, p.y, 10 + r() * 26, 3 + r() * 5, 0, 0, Math.PI * 2); g.fill();
      }
      // حافة القرية (تراب) ثم العشب
      diamond(-0.6, -0.6, G + 1.2); g.fillStyle = "#9b7a45"; g.fill();
      for (let ty = 0; ty < G; ty++) {
        for (let tx = 0; tx < G; tx++) {
          diamond(tx, ty, 1);
          const even = ((tx >> 1) + (ty >> 1)) % 2 === 0;
          const v = Math.floor(r() * 10) - 5;
          g.fillStyle = even ? `rgb(${104 + v},${168 + v},${62 + v})` : `rgb(${96 + v},${158 + v},${56 + v})`;
          g.fill();
        }
      }
      for (let i = 0; i < 520; i++) {             // خصل عشب وزهور صغيرة
        const p = tileToWorld(r() * G, r() * G);
        const kind = r();
        if (kind < 0.82) {
          g.strokeStyle = r() < 0.5 ? "rgba(60,120,40,0.55)" : "rgba(150,200,90,0.6)"; g.lineWidth = 1.4;
          g.beginPath(); g.moveTo(p.x, p.y); g.lineTo(p.x - 2, p.y - 5); g.moveTo(p.x, p.y); g.lineTo(p.x + 2, p.y - 5); g.stroke();
        } else {
          g.fillStyle = ["#fff3b0", "#ffb3c6", "#ffffff", "#c9a0ff"][Math.floor(r() * 4)];
          g.beginPath(); g.arc(p.x, p.y, 1.8, 0, Math.PI * 2); g.fill();
        }
      }
      // نخيل وصخور زينة برا القرية
      for (let i = 0; i < 34; i++) {
        let tx, ty;
        do { tx = -MARGIN + 0.5 + r() * (n - 1); ty = -MARGIN + 0.5 + r() * (n - 1); } while (tx > -1.5 && tx < G + 1.5 && ty > -1.5 && ty < G + 1.5);
        const p = tileToWorld(tx, ty);
        if (r() < 0.6) drawPalm(g, p.x, p.y, 30 + r() * 16, r()); else drawRock(g, p.x, p.y, 20 + r() * 14, r());
      }
      ground = c;
    }

    // ─────────── رسم بالكود (للي ما له صورة) ───────────
    function prism(g, cx, by, w, h, top, left, right) {
      const hw = w / 2, hh = w / 4;
      g.fillStyle = left; g.beginPath(); g.moveTo(cx - hw, by - hh); g.lineTo(cx, by); g.lineTo(cx, by - h); g.lineTo(cx - hw, by - hh - h); g.closePath(); g.fill();
      g.fillStyle = right; g.beginPath(); g.moveTo(cx + hw, by - hh); g.lineTo(cx, by); g.lineTo(cx, by - h); g.lineTo(cx + hw, by - hh - h); g.closePath(); g.fill();
      g.fillStyle = top; g.beginPath(); g.moveTo(cx, by - h); g.lineTo(cx - hw, by - hh - h); g.lineTo(cx, by - 2 * hh - h); g.lineTo(cx + hw, by - hh - h); g.closePath(); g.fill();
    }
    function tileBase(g, cx, by, w) {
      const hw = w / 2, hh = w / 4;
      g.fillStyle = "#7a5a32"; g.beginPath(); g.moveTo(cx - hw, by - hh); g.lineTo(cx, by); g.lineTo(cx + hw, by - hh); g.lineTo(cx + hw, by - hh + 4); g.lineTo(cx, by + 4); g.lineTo(cx - hw, by - hh + 4); g.closePath(); g.fill();
      g.fillStyle = "#6fae45"; g.beginPath(); g.moveTo(cx - hw, by - hh); g.lineTo(cx, by); g.lineTo(cx + hw, by - hh); g.lineTo(cx, by - 2 * hh); g.closePath(); g.fill();
    }
    function drawPalm(g, x, y, h, seed) {
      g.fillStyle = "rgba(0,0,0,0.18)"; g.beginPath(); g.ellipse(x + 6, y, h * 0.35, h * 0.12, 0, 0, Math.PI * 2); g.fill();
      const lean = (seed - 0.5) * h * 0.5;
      g.strokeStyle = "#8a5a2b"; g.lineWidth = h * 0.09; g.lineCap = "round";
      g.beginPath(); g.moveTo(x, y); g.quadraticCurveTo(x + lean * 0.2, y - h * 0.6, x + lean, y - h); g.stroke();
      g.strokeStyle = "#6d4520"; g.lineWidth = 1;
      for (let i = 1; i < 6; i++) { const t = i / 6; g.beginPath(); g.moveTo(x + lean * t * t - 3, y - h * t); g.lineTo(x + lean * t * t + 3, y - h * t); g.stroke(); }
      const tx = x + lean, ty = y - h;
      for (let i = 0; i < 9; i++) {
        const a = (i / 9) * Math.PI * 2 + seed;
        g.fillStyle = i % 3 === 0 ? "#2f7a26" : i % 3 === 1 ? "#4c9e34" : "#63b443";
        g.save(); g.translate(tx, ty); g.rotate(a); g.beginPath(); g.ellipse(h * 0.32, h * 0.05, h * 0.36, h * 0.11, 0.5, 0, Math.PI * 2); g.fill(); g.restore();
      }
      g.fillStyle = "#c58b2c"; g.beginPath(); g.arc(tx, ty + 2, h * 0.05, 0, Math.PI * 2); g.fill();
    }
    function drawRock(g, x, y, s, seed) {
      g.fillStyle = "rgba(0,0,0,0.2)"; g.beginPath(); g.ellipse(x + 3, y, s * 0.8, s * 0.3, 0, 0, Math.PI * 2); g.fill();
      const pts = 7, r = rng(Math.floor(seed * 1e6) + 3);
      g.fillStyle = "#b89468"; g.beginPath();
      for (let i = 0; i < pts; i++) { const a = Math.PI + (i / (pts - 1)) * Math.PI; const rr = s * (0.7 + r() * 0.35); g.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr * 0.9); }
      g.closePath(); g.fill();
      g.fillStyle = "#d6b98c"; g.beginPath(); g.ellipse(x - s * 0.2, y - s * 0.55, s * 0.35, s * 0.18, -0.3, 0, Math.PI * 2); g.fill();
      g.fillStyle = "#8c6b45"; g.beginPath(); g.ellipse(x + s * 0.35, y - s * 0.15, s * 0.28, s * 0.14, 0.2, 0, Math.PI * 2); g.fill();
    }
    function drawBush(g, x, y, s) {
      g.fillStyle = "rgba(0,0,0,0.18)"; g.beginPath(); g.ellipse(x + 2, y, s * 0.7, s * 0.25, 0, 0, Math.PI * 2); g.fill();
      [[-0.35, -0.35, 0.42, "#3d8a2e"], [0.3, -0.38, 0.4, "#469a34"], [0, -0.62, 0.45, "#57ad3d"]].forEach(([dx, dy, r, c]) => {
        g.fillStyle = c; g.beginPath(); g.arc(x + dx * s, y + dy * s, r * s, 0, Math.PI * 2); g.fill();
      });
      g.fillStyle = "#ff8fb1";
      [[-0.3, -0.55], [0.15, -0.8], [0.35, -0.45], [-0.05, -0.4]].forEach(([dx, dy]) => { g.beginPath(); g.arc(x + dx * s, y + dy * s, s * 0.08, 0, Math.PI * 2); g.fill(); });
    }
    function lin(g, x0, y0, x1, y1, stops) {            // تدرّج (أو أول لون لو ما فيه دعم)
      const gr = g.createLinearGradient ? g.createLinearGradient(x0, y0, x1, y1) : null;
      if (!gr || !gr.addColorStop) return stops[0][1];
      stops.forEach(([t, c]) => gr.addColorStop(t, c));
      return gr;
    }
    function drum(g, cx, cy, rx, ry, h, side, top, band, rim) {   // أسطوانة متساوية القياس
      g.fillStyle = side; g.beginPath(); g.ellipse(cx, cy, rx, ry, 0, 0, Math.PI); g.lineTo(cx - rx, cy - h);
      g.ellipse(cx, cy - h, rx, ry, 0, Math.PI, 0, true); g.closePath(); g.fill();
      if (band) { g.strokeStyle = band; g.lineWidth = h * 0.24; g.beginPath(); g.ellipse(cx, cy - h * 0.42, rx, ry, 0, 0.05, Math.PI - 0.05); g.stroke(); }
      g.fillStyle = top; g.beginPath(); g.ellipse(cx, cy - h, rx, ry, 0, 0, Math.PI * 2); g.fill();
      if (rim) { g.strokeStyle = rim; g.lineWidth = Math.max(1.5, h * 0.12); g.stroke(); }
    }
    function drawArcherTower(g, cx, by, w) {
      tileBase(g, cx, by, w);
      const cy = by - w / 4;
      g.fillStyle = "rgba(0,0,0,0.18)"; g.beginPath(); g.ellipse(cx + w * 0.05, cy + w * 0.02, w * 0.3, w * 0.13, 0, 0, Math.PI * 2); g.fill();
      prism(g, cx, cy + w * 0.12, w * 0.46, w * 0.12, "#ead3a2", "#cda76c", "#a98550");          // القاعدة
      const bodyB = cy + w * 0.02, bodyH = w * 0.62;
      prism(g, cx, bodyB, w * 0.36, bodyH, "#f0dcae",
        lin(g, cx - w * 0.2, 0, cx, 0, [[0, "#d9b77d"], [1, "#c59e62"]]), lin(g, cx, 0, cx + w * 0.2, 0, [[0, "#a7834f"], [1, "#8f6c3d"]]));
      // شريط فيروزي + فتحات السهام
      g.fillStyle = "#2aa9a0"; g.beginPath(); g.moveTo(cx - w * 0.18, bodyB - w * 0.09 - bodyH * 0.55); g.lineTo(cx, bodyB - bodyH * 0.55);
      g.lineTo(cx + w * 0.18, bodyB - w * 0.09 - bodyH * 0.55); g.lineTo(cx + w * 0.18, bodyB - w * 0.09 - bodyH * 0.55 - w * 0.04);
      g.lineTo(cx, bodyB - bodyH * 0.55 - w * 0.04); g.lineTo(cx - w * 0.18, bodyB - w * 0.09 - bodyH * 0.55 - w * 0.04); g.closePath(); g.fill();
      g.fillStyle = "#3b2a17";
      [[-0.09, 0.3], [0.09, 0.3], [-0.09, 0.72], [0.09, 0.72]].forEach(([dx, t]) => { g.fillRect(cx + dx * w - w * 0.012, bodyB - bodyH * t - w * 0.05 - Math.abs(dx) * w * 0.5, w * 0.024, w * 0.07); });
      g.fillStyle = "#6b4321"; g.beginPath(); g.moveTo(cx - w * 0.05, bodyB - w * 0.015); g.lineTo(cx - w * 0.05, bodyB - w * 0.13); g.quadraticCurveTo(cx - w * 0.025, bodyB - w * 0.17, cx, bodyB - w * 0.15); g.lineTo(cx, bodyB); g.closePath(); g.fill();
      // منصة خشب + شرفات
      const topB = bodyB - bodyH;
      prism(g, cx, topB + w * 0.05, w * 0.52, w * 0.07, "#c58a4d", "#9a6431", "#7b4c22");
      g.fillStyle = "#f0dcae";
      for (let i = -2; i <= 2; i++) { const x = cx + i * w * 0.1, y = topB - w * 0.07 + Math.abs(i) * -w * 0.025 + w * 0.05; g.fillRect(x - w * 0.025, y - w * 0.07, w * 0.05, w * 0.07); }
      // مظلة مخططة (هرم) + قبة ذهبية + راية
      const apex = topB - w * 0.5, eaveY = topB - w * 0.1;
      const stripes = 6;
      for (let i = 0; i < stripes; i++) {
        const x0 = cx - w * 0.3 + (i / stripes) * w * 0.6, x1 = cx - w * 0.3 + ((i + 1) / stripes) * w * 0.6;
        const y0 = eaveY + (1 - Math.abs((x0 - cx) / (w * 0.3))) * w * 0.07, y1 = eaveY + (1 - Math.abs((x1 - cx) / (w * 0.3))) * w * 0.07;
        g.fillStyle = i % 2 ? "#f4efe1" : (x0 < cx ? "#28a79d" : "#1e8a82");
        g.beginPath(); g.moveTo(cx, apex); g.lineTo(x0, y0); g.lineTo(x1, y1); g.closePath(); g.fill();
      }
      g.fillStyle = "#e6b53c"; g.beginPath(); g.arc(cx, apex + w * 0.005, w * 0.045, Math.PI, 0); g.fill();
      g.fillStyle = "#f6d977"; g.beginPath(); g.arc(cx - w * 0.012, apex - w * 0.01, w * 0.014, 0, Math.PI * 2); g.fill();
      g.strokeStyle = "#7b4f27"; g.lineWidth = Math.max(1.5, w * 0.012); g.beginPath(); g.moveTo(cx, apex); g.lineTo(cx, apex - w * 0.16); g.stroke();
      g.fillStyle = "#c8323c"; g.beginPath(); g.moveTo(cx, apex - w * 0.16); g.quadraticCurveTo(cx + w * 0.08, apex - w * 0.15, cx + w * 0.13, apex - w * 0.12); g.lineTo(cx, apex - w * 0.09); g.closePath(); g.fill();
    }
    function drawCannon(g, cx, by, w) {
      tileBase(g, cx, by, w);
      const cy = by - w / 4;
      g.fillStyle = "rgba(0,0,0,0.2)"; g.beginPath(); g.ellipse(cx + w * 0.04, cy + w * 0.03, w * 0.34, w * 0.15, 0, 0, Math.PI * 2); g.fill();
      const h = w * 0.13, rx = w * 0.31, ry = w * 0.155;
      drum(g, cx, cy, rx, ry, h, lin(g, cx - rx, 0, cx + rx, 0, [[0, "#dcbb82"], [0.55, "#c39c60"], [1, "#9d7a47"]]),
        lin(g, cx, cy - h - ry, cx, cy - h + ry, [[0, "#f6e4b8"], [1, "#e2c58f"]]), "#2aa9a0", "#e2b33c");
      const ty = cy - h;
      // عربة خشب + عجلتين
      prism(g, cx, ty + w * 0.05, w * 0.2, w * 0.07, "#b77a40", "#8f5a2a", "#744620");
      const wheel = (x, y) => {
        g.fillStyle = "#5a361a"; g.beginPath(); g.ellipse(x, y, w * 0.05, w * 0.065, 0, 0, Math.PI * 2); g.fill();
        g.strokeStyle = "#e2b33c"; g.lineWidth = Math.max(1, w * 0.012); g.stroke();
        g.fillStyle = "#e2b33c"; g.beginPath(); g.arc(x, y, w * 0.016, 0, Math.PI * 2); g.fill();
      };
      wheel(cx - w * 0.1, ty + w * 0.005);
      // الماسورة (برونز) مايلة لفوق
      g.save(); g.translate(cx - w * 0.02, ty - w * 0.055); g.rotate(-0.42);
      const L = w * 0.34;
      g.fillStyle = lin(g, 0, -w * 0.06, 0, w * 0.06, [[0, "#9c8466"], [0.35, "#6e5a44"], [1, "#2f261d"]]);
      g.beginPath(); g.moveTo(-L * 0.35, -w * 0.062); g.lineTo(L * 0.65, -w * 0.045); g.lineTo(L * 0.65, w * 0.045); g.lineTo(-L * 0.35, w * 0.062);
      g.arc(-L * 0.35, 0, w * 0.062, Math.PI / 2, Math.PI * 1.5); g.closePath(); g.fill();
      g.fillStyle = "#e2b33c";
      [[-0.2, 0.066], [0.25, 0.056], [0.6, 0.05]].forEach(([t, r]) => g.fillRect(L * t, -w * r, w * 0.03, w * r * 2));
      g.fillStyle = "#1c150f"; g.beginPath(); g.ellipse(L * 0.65 + w * 0.012, 0, w * 0.016, w * 0.036, 0, 0, Math.PI * 2); g.fill();
      g.fillStyle = "#e2b33c"; g.beginPath(); g.arc(-L * 0.35 - w * 0.06, 0, w * 0.02, 0, Math.PI * 2); g.fill();
      g.restore();
      wheel(cx + w * 0.08, ty + w * 0.03);
      // كرات المدفع
      g.fillStyle = "#33333b";
      [[-0.2, 0.05], [-0.15, 0.075], [-0.24, 0.08]].forEach(([dx, dy]) => { g.beginPath(); g.arc(cx + dx * w, ty + dy * w, w * 0.026, 0, Math.PI * 2); g.fill(); });
      g.fillStyle = "rgba(255,255,255,0.35)";
      [[-0.2, 0.05], [-0.15, 0.075], [-0.24, 0.08]].forEach(([dx, dy]) => { g.beginPath(); g.arc(cx + dx * w - w * 0.008, ty + dy * w - w * 0.01, w * 0.008, 0, Math.PI * 2); g.fill(); });
    }
    function drawWall(g, cx, by, w, level, links) {
      const h = w * (0.32 + level * 0.02);
      const tones = level >= 5 ? ["#f0dcae", "#cfa868", "#a98447"] : ["#e6cc98", "#c9a46a", "#a88552"];
      if (links.r) { const q = tileToWorldScaled(0.5, 0, w); prism(g, cx + q.x, by + q.y, w * 0.52, h * 0.8, ...tones); }
      if (links.d) { const q = tileToWorldScaled(0, 0.5, w); prism(g, cx + q.x, by + q.y, w * 0.52, h * 0.8, ...tones); }
      prism(g, cx, by, w * 0.62, h, ...tones);
      g.fillStyle = tones[0]; g.fillRect(cx - w * 0.07, by - h - w * 0.2, w * 0.14, w * 0.06);
    }
    function tileToWorldScaled(dx, dy, w) { return { x: (dx - dy) * w / 2, y: (dx + dy) * w / 4 }; }
    function drawFallback(g, cx, by, w, b) {
      tileBase(g, cx, by, w);
      prism(g, cx, by - w * 0.08, w * 0.7, w * 0.4, "#e6cc98", "#c9a46a", "#a88552");
      g.font = `${Math.round(w * 0.28)}px sans-serif`; g.textAlign = "center"; g.textBaseline = "middle";
      g.fillText(opts.emojiOf ? opts.emojiOf(b.kind) : "🏠", cx, by - w * 0.5);
    }

    // ─────────── عناصر القرية ───────────
    function geom(b) {
      const s = sz(b);
      const bottom = tileToWorld(b.x + s, b.y + s);
      const center = tileToWorld(b.x + s / 2, b.y + s / 2);
      return { s, bottom, center, w: s * TW };
    }
    function spriteTop(b) {              // أعلى نقطة بالمبنى على الشاشة (من طول الصورة الفعلي)
      const g = geom(b), p = toScreen(g.bottom.x, g.bottom.y), sw = g.w * cam.z;
      const img = b.kind !== "wall" && ready(spriteName(b));
      const h = img ? img.naturalHeight * sw / img.naturalWidth : sw * (b.kind === "wall" ? 0.7 : b.kind === "bush" ? 0.55 : 0.85);
      return { x: p.x, y: p.y + sw * 0.035 - h };
    }
    function drawItem(b, opts2) {
      const { s, bottom, w } = geom(b);
      const p = toScreen(bottom.x, bottom.y), z = cam.z;
      const sw = w * z;
      const isSel = selected === b.id;
      let scale = 1;
      if (isSel) { const t = Math.min(1, (performance.now() - selectT) / 260); scale = 1 + Math.sin(t * Math.PI) * 0.07; }
      const fx = b.fx;
      if (fx && fx.pop) { const t = (performance.now() - fx.pop) / 450; if (t < 1) scale *= 1 + Math.sin(t * Math.PI) * 0.12 * (1 - t); }
      const building = b.job === "build" && b.level === 0;
      ctx.save();
      if (opts2 && opts2.alpha != null) ctx.globalAlpha = opts2.alpha;
      if (building) {                                     // أرض البناء
        const fp = footprintScreen(b.x, b.y, s);
        ctx.fillStyle = "rgba(122,86,44,0.85)"; pathPoly(fp); ctx.fill();
        ctx.globalAlpha *= 0.42;
      }
      ctx.translate(p.x, p.y + sw * 0.035); ctx.scale(scale, scale);
      if (b.rot) ctx.scale(-1, 1);
      const name = spriteName(b);
      const img = ready(name);
      if (b.kind === "wall") {
        drawWall(ctx, 0, -sw * 0.035, sw, b.level || 1, opts2 && opts2.links || {});
      } else if (img) {
        const ih = img.naturalHeight * sw / img.naturalWidth;
        ctx.drawImage(img, -sw / 2, -ih, sw, ih);
        if (isSel) {
          ctx.globalCompositeOperation = "lighter";
          ctx.globalAlpha = (ctx.globalAlpha || 1) * (0.12 + 0.08 * Math.sin(performance.now() / 200));
          ctx.drawImage(img, -sw / 2, -ih, sw, ih);
        }
      } else if (b.kind === "archer_tower") drawArcherTower(ctx, 0, 0, sw);
      else if (b.kind === "cannon") drawCannon(ctx, 0, 0, sw);
      else if (b.kind === "palms") { drawPalm(ctx, -sw * 0.12, -sw * 0.2, sw * 0.42, (b.id % 7) / 7); drawPalm(ctx, sw * 0.14, -sw * 0.12, sw * 0.34, ((b.id + 3) % 7) / 7); }
      else if (b.kind === "rock") drawRock(ctx, 0, -sw * 0.2, sw * 0.32, (b.id % 5) / 5);
      else if (b.kind === "bush") drawBush(ctx, 0, -sw * 0.15, sw * 0.42);
      else drawFallback(ctx, 0, 0, sw, b);
      ctx.restore();
      if (b.job) drawScaffold(b);
    }
    // ─────────── الجنود: هيكل مشي (رجلين تتحرك بالتناوب + جسم يطلع وينزل ويتمايل) ───────────
    // الصورة وحدة لكل جندي؛ نقسمها: الجسم فوق، والرجلين (النص اليسار واليمين تحت الورك) كل وحدة تتحرك لحالها.
    // الخطوة مربوطة بالمسافة اللي مشاها (phase) ← الرجلين ما تنزلق على الأرض.
    const TROOP_H = { giant: 1.4, knight: 1.15, healer: 1.2, wizard: 1.05, catapult: 1.3, ram: 1.25, siege_cannon: 1.2 };
    const HIP = { warrior: 0.64, archer: 0.62, giant: 0.66, wizard: 0.68, healer: 0.7, knight: 0.64, catapult: 1, ram: 1, siege_cannon: 1 };
    const RIGID = { catapult: 1, ram: 1, siege_cannon: 1 };       // آلات الحصار: قطعة وحدة على عجلات (بدون رجول)
    const STRIDE = 0.42;                                    // طول الخطوة (بالمربعات) لكل نص دورة
    function figure(c, kind, x, y, o) {
      o = o || {};
      const h = TH * 1.9 * cam.z * (TROOP_H[kind] || 1) * (o.scale || 1), img = troopImages[kind];
      const m = Math.max(0, Math.min(1, o.move || 0)), ph = (o.phase || 0) * Math.PI * 2;
      const sn = Math.sin(ph), cs = Math.cos(ph), tt = performance.now() / 1000;
      const bob = m * h * 0.035 * Math.abs(cs) + (1 - m) * h * 0.006 * (1 + Math.sin(tt * 2.2 + (o.seed || 0)));
      const fall = Math.max(0, Math.min(1, o.fall || 0));
      c.save();
      c.globalAlpha *= o.alpha == null ? 1 : o.alpha;
      const sh = 1 - bob / h * 3;                                     // الظل يصغر لما يرتفع
      c.fillStyle = "rgba(0,0,0,0.26)"; c.beginPath(); c.ellipse(x, y, h * 0.22 * sh, h * 0.08 * sh, 0, 0, Math.PI * 2); c.fill();
      c.translate(x + (o.lunge || 0), y);
      if (o.flip) c.scale(-1, 1);
      if (fall) c.rotate(-fall * 1.35);                               // يطيح على ظهره
      if (!(img && img.complete && img.naturalWidth)) {
        c.translate(0, -bob);
        c.fillStyle = "#2bb3a3"; c.strokeStyle = "#f2c14e"; c.lineWidth = 2;
        c.beginPath(); c.arc(0, -h * 0.4, h * 0.3, 0, Math.PI * 2); c.fill(); c.stroke();
        c.font = `${Math.round(h * 0.34)}px system-ui, sans-serif`; c.textAlign = "center"; c.textBaseline = "middle";
        c.fillStyle = "#fff"; c.fillText(opts.troopEmoji ? opts.troopEmoji(kind) : "⚔️", 0, -h * 0.4);
        c.restore(); return h;
      }
      const W = img.naturalWidth, H = img.naturalHeight, w = W * h / H;
      if (RIGID[kind]) {                                              // تتدحرج: هزة خفيفة مع المشي
        c.translate(0, -bob * 0.5);
        c.rotate(m * 0.03 * sn + (o.lean || 0));
        c.drawImage(img, -w / 2, -h, w, h);
        c.restore();
        return h;
      }
      const hip = HIP[kind] || 0.64, hipY = -h * (1 - hip), legH = h * (1 - hip), srcHip = H * hip;
      const A = 0.2 * m, L = h * 0.07 * m;                           // زاوية الرجل وارتفاع الخطوة
      for (const side of [-1, 1]) {                                   // الرجل اللي ورا أول
        const swing = side * sn, lift = L * Math.max(0, side * sn);
        c.save();
        c.translate(side * w * 0.11, hipY);
        c.rotate(swing * A);
        c.translate(0, -lift - bob * 0.35);
        const sx = side < 0 ? 0 : W / 2;
        c.drawImage(img, sx, srcHip, W / 2, H - srcHip, (side < 0 ? -w / 2 : 0) - side * w * 0.11, 0, w / 2, legH);
        c.restore();
      }
      c.save();                                                       // الجسم: يطلع وينزل ويتمايل ويميل لقدام
      c.translate(0, hipY - bob);
      c.rotate(m * (0.045 * sn + 0.06) + (o.lean || 0));
      const over = h * 0.05;                                          // يغطي خط الورك
      c.drawImage(img, 0, 0, W, srcHip + H * 0.05, -w / 2, -hip * h, w, hip * h + over);
      c.restore();
      c.restore();
      return h;
    }
    // الجنود بالمعسكر: كل واحد يمشي لنقطة حول النار، يوقف شوي يتلفت، ويمشي لغيرها
    const walkers = new Map();
    let walkAt = 0;
    const WALK_SPEED = { giant: 0.32, knight: 0.42, healer: 0.38 };
    function rnd(seed) { const v = Math.sin(seed * 12.9898) * 43758.5453; return v - Math.floor(v); }
    function drawTroops(camp, list) {
      if (!list.length || camp.id === hidden || camp.level < 1) return;
      const s = sizeOf(camp.kind), cx = camp.x + s / 2, cy = camp.y + s / 2;
      const now = performance.now() / 1000, dt = paused ? 0 : Math.min(0.1, Math.max(0, now - (walkAt || now)));
      const sector = (Math.PI * 2) / Math.max(1, list.length);
      const pick = (wk) => {                                 // كل جندي له جهة حول النار (ما يتكدسون)
        wk.n++;
        const a = (wk.slot + rnd(wk.seed + wk.n * 7.1)) * sector, r = 0.9 + rnd(wk.seed + wk.n * 3.7) * 0.9;
        wk.tx = cx + Math.cos(a) * r; wk.ty = cy + Math.sin(a) * r;
      };
      const spots = list.map((kind, i) => {
        const key = camp.id + ":" + i;
        let wk = walkers.get(key);
        if (wk) wk.slot = i;
        if (!wk || wk.kind !== kind) {
          const seed = camp.id * 31 + i * 17;
          wk = { kind, seed, slot: i, n: 0, phase: rnd(seed), idle: rnd(seed + 1) * 3, flip: false };
          pick(wk); wk.x = wk.tx; wk.y = wk.ty; pick(wk);
          walkers.set(key, wk);
        }
        let move = 0;
        if (wk.idle > 0) { wk.idle -= dt; }
        else {
          const dx = wk.tx - wk.x, dy = wk.ty - wk.y, d = Math.hypot(dx, dy), step = (WALK_SPEED[kind] || 0.5) * dt;
          if (d <= step || d < 0.01) { wk.x = wk.tx; wk.y = wk.ty; wk.idle = 1.2 + rnd(wk.seed + wk.n) * 3.5; pick(wk); }
          else {
            wk.x += dx / d * step; wk.y += dy / d * step; wk.phase += step / (STRIDE * 2); move = 1;
            if (Math.abs(dx - dy) > 0.02) wk.flip = (dx - dy) < 0;       // اتجاهه على الشاشة
          }
        }
        wk.move = (wk.move || 0) + (move - (wk.move || 0)) * Math.min(1, dt * 8);   // يبدأ ويوقف بنعومة
        const w = tileToWorld(wk.x, wk.y);
        return { kind, p: toScreen(w.x, w.y), wk };
      }).sort((a, b) => a.p.y - b.p.y);
      for (const q of spots) figure(ctx, q.kind, q.p.x, q.p.y, { flip: q.wk.flip, phase: q.wk.phase, move: q.wk.move, seed: q.wk.seed, scale: 0.8 });
    }
    function campTroops() {                                  // نوزّع الجنود على المعسكرات (١٢ بالكثير بكل معسكر — للشكل بس)
      const camps = items.filter((b) => b.kind === "army_camp" && b.level >= 1).sort((a, b) => a.id - b.id);
      const out = new Map(camps.map((c) => [c.id, []]));
      if (!camps.length) return out;
      troops.slice(0, camps.length * 12).forEach((kind, i) => out.get(camps[i % camps.length].id).push(kind));
      return out;
    }

    function footprintScreen(x, y, s) {
      return [tileToWorld(x, y), tileToWorld(x + s, y), tileToWorld(x + s, y + s), tileToWorld(x, y + s)].map((q) => toScreen(q.x, q.y));
    }
    function pathPoly(pts) { ctx.beginPath(); pts.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y))); ctx.closePath(); }

    function drawScaffold(b) {
      const { s } = geom(b);
      const fp = footprintScreen(b.x, b.y, s), z = cam.z, h = s * TW * z * 0.55;
      const t = performance.now() / 1000;
      if (b.job !== "clear") {
        ctx.strokeStyle = "rgba(139,94,52,0.95)"; ctx.lineWidth = Math.max(1.5, 3 * z);
        [fp[1], fp[2], fp[3]].forEach((q) => { ctx.beginPath(); ctx.moveTo(q.x, q.y); ctx.lineTo(q.x, q.y - h); ctx.stroke(); });
        ctx.beginPath(); ctx.moveTo(fp[3].x, fp[3].y - h * 0.5); ctx.lineTo(fp[2].x, fp[2].y - h * 0.5); ctx.lineTo(fp[1].x, fp[1].y - h * 0.5); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(fp[3].x, fp[3].y - h); ctx.lineTo(fp[2].x, fp[2].y - h); ctx.lineTo(fp[1].x, fp[1].y - h); ctx.stroke();
        ctx.lineWidth = Math.max(1, 2 * z);
        ctx.beginPath(); ctx.moveTo(fp[3].x, fp[3].y); ctx.lineTo(fp[2].x, fp[2].y - h * 0.5); ctx.moveTo(fp[2].x, fp[2].y); ctx.lineTo(fp[1].x, fp[1].y - h * 0.5); ctx.stroke();
      }
      // العامل يدق
      const wx = fp[2].x + (fp[3].x - fp[2].x) * 0.3, wy = fp[2].y + (fp[3].y - fp[2].y) * 0.3 - 4 * z;
      const k = Math.max(0.6, z);
      const hit = Math.sin(t * 9) > 0.6;
      ctx.fillStyle = "#2f5fb3"; ctx.fillRect(wx - 4 * k, wy - 12 * k, 8 * k, 9 * k);
      ctx.fillStyle = "#f1c27d"; ctx.beginPath(); ctx.arc(wx, wy - 15 * k, 4 * k, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#f4a259"; ctx.beginPath(); ctx.arc(wx, wy - 17 * k, 4.4 * k, Math.PI, 0); ctx.fill();
      ctx.strokeStyle = "#5b3a1e"; ctx.lineWidth = 2 * k;
      ctx.save(); ctx.translate(wx + 4 * k, wy - 9 * k); ctx.rotate(hit ? 0.9 : -0.4);
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(8 * k, -6 * k); ctx.stroke();
      ctx.fillStyle = "#777"; ctx.fillRect(6 * k, -9 * k, 5 * k, 4 * k); ctx.restore();
      if (hit && frame % 6 === 0) spawn("dust", wx + 10 * k, wy - 6 * k, 2);
    }

    let wallAt = new Map();                 // "x,y" ← رقم السور (بحث فوري بدل المرور على كل المباني بكل إطار)
    function wallLinks(b) {
      const r = wallAt.get((b.x + 1) + "," + b.y), d = wallAt.get(b.x + "," + (b.y + 1));
      return { r: r != null && r !== hidden, d: d != null && d !== hidden };
    }

    // فقاعة الجمع فوق المنجم/البئر
    function storedNow(b) {
      if (b.cap == null) return 0;
      return Math.min(b.cap, b.stored + (b.rate || 0) * Math.max(0, serverNow() - (b.t0 || serverNow())) / 3600);
    }
    function bubbleOf(b) {
      if (b.cap == null || b.id === hidden) return null;
      const amount = storedNow(b);
      if (amount < Math.max(10, b.cap * 0.02)) return null;
      const top = spriteTop(b);
      const bob = Math.sin(performance.now() / 380 + b.id) * 4;
      return { x: top.x, y: top.y + 6 + bob, r: 19, full: amount >= b.cap, res: opts.producesOf ? opts.producesOf(b.kind) : "gold" };
    }
    function drawBubble(bb) {
      ctx.save();
      ctx.fillStyle = "rgba(0,0,0,0.25)"; ctx.beginPath(); ctx.ellipse(bb.x, bb.y + bb.r + 6, 10, 3, 0, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = bb.full ? "#ffe1e1" : "#ffffff"; ctx.strokeStyle = bb.full ? "#e03131" : "#c89b3c"; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.arc(bb.x, bb.y, bb.r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(bb.x - 6, bb.y + bb.r - 2); ctx.lineTo(bb.x, bb.y + bb.r + 7); ctx.lineTo(bb.x + 6, bb.y + bb.r - 2); ctx.fill();
      if (bb.res === "elixir") {
        ctx.fillStyle = "#a23be0"; ctx.beginPath(); ctx.moveTo(bb.x, bb.y - 11); ctx.bezierCurveTo(bb.x + 10, bb.y, bb.x + 9, bb.y + 10, bb.x, bb.y + 10);
        ctx.bezierCurveTo(bb.x - 9, bb.y + 10, bb.x - 10, bb.y, bb.x, bb.y - 11); ctx.fill();
        ctx.fillStyle = "rgba(255,255,255,0.6)"; ctx.beginPath(); ctx.arc(bb.x - 3, bb.y + 2, 2.5, 0, Math.PI * 2); ctx.fill();
      } else {
        ctx.fillStyle = "#f2b705"; ctx.strokeStyle = "#a87503"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(bb.x, bb.y, 10, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.fillStyle = "#ffe066"; ctx.beginPath(); ctx.arc(bb.x - 2, bb.y - 2, 5, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore();
    }

    // شريط التقدم والوقت
    function fmtLeft(sec) {
      sec = Math.max(0, Math.ceil(sec));
      const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
      if (d) return `${d}ي ${h}س`;
      if (h) return `${h}س ${m}د`;
      if (m) return `${m}د ${s}ث`;
      return `${s}ث`;
    }
    function drawProgress(b) {
      drawBar(b, b.start, b.end, (b.job === "clear" ? "🧹 " : "🔨 ") + fmtLeft(b.end - serverNow()));
    }
    function drawBar(b, start, end, label, c0, c1) {
      const top = spriteTop(b);
      const y = top.y - 8, x = top.x;
      const total = Math.max(1, end - start), left = end - serverNow();
      const pct = clamp(1 - left / total, 0, 1);
      const bw = 74, bh = 10;
      ctx.save();
      ctx.fillStyle = "rgba(20,14,8,0.75)"; roundRect(x - bw / 2 - 2, y - 2, bw + 4, bh + 4, 6); ctx.fill();
      const grad = ctx.createLinearGradient(x - bw / 2, y, x + bw / 2, y);
      if (grad) { grad.addColorStop(0, c0 || "#5fd35f"); grad.addColorStop(1, c1 || "#b8f05a"); ctx.fillStyle = grad; } else ctx.fillStyle = c0 || "#5fd35f";
      roundRect(x + bw / 2 - bw * pct, y, bw * pct, bh, 5); ctx.fill();          // يتعبى من اليمين (عربي)
      ctx.font = "bold 12px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "bottom";
      ctx.lineWidth = 3; ctx.strokeStyle = "rgba(0,0,0,0.75)"; ctx.fillStyle = "#fff";
      ctx.strokeText(label, x, y - 3); ctx.fillText(label, x, y - 3);
      ctx.restore();
    }
    function roundRect(x, y, w, h, r) {
      ctx.beginPath(); ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r); ctx.lineTo(x + w, y + h - r);
      ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h); ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r); ctx.lineTo(x, y + r);
      ctx.quadraticCurveTo(x, y, x + r, y); ctx.closePath();
    }
    function drawLabel(b) {
      const top = spriteTop(b);
      const y = top.y - (b.job ? 40 : 18);
      const text = nameOf(b) + (b.level ? ` • مستوى ${b.level}` : "");
      ctx.save(); ctx.font = "bold 13px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const w = (ctx.measureText(text).width || 80) + 22;
      ctx.fillStyle = "rgba(43,24,8,0.85)"; roundRect(top.x - w / 2, y - 13, w, 26, 13); ctx.fill();
      ctx.strokeStyle = "#e8b84a"; ctx.lineWidth = 1.5; ctx.stroke();
      ctx.fillStyle = "#ffe9b0"; ctx.fillText(text, top.x, y + 1); ctx.restore();
    }

    // ─────────── المؤثرات ───────────
    function spawn(type, x, y, n, color) {
      for (let i = 0; i < n; i++) {
        const a = Math.random() * Math.PI * 2, sp = type === "confetti" ? 2 + Math.random() * 4 : type === "spark" ? 0.5 + Math.random() * 2 : 0.4 + Math.random() * 1.2;
        particles.push({
          type, x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp - (type === "confetti" ? 4 : type === "smoke" ? 0.6 : 1), life: 0,
          max: type === "confetti" ? 70 : type === "smoke" ? 90 : type === "spark" ? 40 : 34, size: type === "smoke" ? 6 + Math.random() * 6 : 2 + Math.random() * 3,
          color: color || (type === "confetti" ? ["#ffd43b", "#ff6b6b", "#4dabf7", "#69db7c", "#da77f2"][i % 5] : type === "dust" ? "rgba(150,120,80,0.7)" : "#ffe066"),
          rot: Math.random() * 6,
        });
      }
      if (particles.length > 500) particles.splice(0, particles.length - 500);
    }
    function stepParticles() {
      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        p.life++; p.x += p.vx; p.y += p.vy;
        if (p.type === "confetti") { p.vy += 0.18; p.vx *= 0.98; p.rot += 0.2; }
        else if (p.type === "smoke") { p.vy *= 0.99; p.size += 0.15; p.vx += 0.01; }
        else { p.vx *= 0.95; p.vy *= 0.95; }
        if (p.life > p.max) particles.splice(i, 1);
      }
      for (let i = floats.length - 1; i >= 0; i--) { floats[i].life++; if (floats[i].life > 70) floats.splice(i, 1); }
      for (let i = rings.length - 1; i >= 0; i--) { rings[i].life++; if (rings[i].life > 32) rings.splice(i, 1); }
    }
    function drawParticles() {
      for (const p of particles) {
        const a = 1 - p.life / p.max;
        ctx.globalAlpha = Math.max(0, a);
        if (p.type === "confetti") { ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot); ctx.fillStyle = p.color; ctx.fillRect(-3, -1.5, 6, 3); ctx.restore(); }
        else if (p.type === "spark") {
          ctx.fillStyle = p.color; ctx.beginPath();
          for (let k = 0; k < 4; k++) { const ang = k * Math.PI / 2 + p.rot; ctx.lineTo(p.x + Math.cos(ang) * p.size * 2, p.y + Math.sin(ang) * p.size * 2); ctx.lineTo(p.x + Math.cos(ang + Math.PI / 4) * p.size * 0.6, p.y + Math.sin(ang + Math.PI / 4) * p.size * 0.6); }
          ctx.closePath(); ctx.fill();
        } else { ctx.fillStyle = p.color; ctx.beginPath(); ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2); ctx.fill(); }
      }
      ctx.globalAlpha = 1;
      for (const r of rings) {
        const t = r.life / 32;
        ctx.strokeStyle = `rgba(255,230,120,${1 - t})`; ctx.lineWidth = 4 * (1 - t) + 1;
        ctx.beginPath(); ctx.ellipse(r.x, r.y, 20 + t * 80, (20 + t * 80) / 2, 0, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      for (const f of floats) {
        const t = f.life / 70;
        ctx.globalAlpha = t < 0.75 ? 1 : 1 - (t - 0.75) / 0.25;
        ctx.font = `900 ${f.big ? 22 : 17}px system-ui, sans-serif`;
        ctx.lineWidth = 4; ctx.strokeStyle = "rgba(0,0,0,0.7)"; ctx.fillStyle = f.color;
        const y = f.y - easeOut(Math.min(1, t * 1.4)) * 46;
        ctx.strokeText(f.text, f.x, y); ctx.fillText(f.text, f.x, y);
      }
      ctx.globalAlpha = 1;
    }
    function ambient(b) {               // حركة دائمة خفيفة: دخان المختبر، نار المعسكر، توهج الإكسير، لمعة الذهب
      if (b.level < 1 || b.id === hidden) return;
      const g = geom(b), c = toScreen(g.center.x, g.center.y), w = g.w * cam.z, t = performance.now() / 1000;
      if (b.kind === "barracks" && armyState && armyState.queue && armyState.queue.length && frame % 9 === 0) {
        spawn("spark", c.x + (Math.random() - 0.5) * w * 0.3, c.y - w * 0.35, 2, "#ffcf6b");     // سندان الثكنة يشتغل
      }
      if (b.kind === "laboratory" && frame % 14 === 0) spawn("smoke", c.x + w * 0.18 * (b.rot ? -1 : 1), c.y - w * 0.72, 1, "rgba(190,120,255,0.35)");
      if (b.kind === "army_camp") {
        const fl = 0.55 + 0.25 * Math.sin(t * 13) + 0.15 * Math.sin(t * 7);
        const grd = ctx.createRadialGradient(c.x, c.y - w * 0.1, 1, c.x, c.y - w * 0.1, w * 0.18);
        if (grd) { grd.addColorStop(0, `rgba(255,170,60,${0.55 * fl})`); grd.addColorStop(1, "rgba(255,120,0,0)"); ctx.fillStyle = grd; ctx.beginPath(); ctx.arc(c.x, c.y - w * 0.1, w * 0.18, 0, Math.PI * 2); ctx.fill(); }
        if (frame % 10 === 0) spawn("spark", c.x, c.y - w * 0.12, 1, "#ffb347");
      }
      if (b.kind === "elixir_collector" || b.kind === "elixir_storage") {
        const pulse = 0.18 + 0.12 * Math.sin(t * 2.4 + b.id);
        const grd = ctx.createRadialGradient(c.x, c.y - w * 0.45, 1, c.x, c.y - w * 0.45, w * 0.35);
        if (grd) { grd.addColorStop(0, `rgba(200,110,255,${pulse})`); grd.addColorStop(1, "rgba(160,60,255,0)"); ctx.fillStyle = grd; ctx.beginPath(); ctx.arc(c.x, c.y - w * 0.45, w * 0.35, 0, Math.PI * 2); ctx.fill(); }
      }
      if ((b.kind === "gold_mine" || b.kind === "gold_storage" || b.kind === "castle") && frame % 40 === b.id % 40) {
        spawn("spark", c.x + (Math.random() - 0.5) * w * 0.5, c.y - w * (0.2 + Math.random() * 0.4), 1, "#fff3a0");
      }
    }

    // ─────────── الرسم ───────────
    function render() {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (!bg) { bg = ctx.createLinearGradient(0, 0, 0, H); if (bg) { bg.addColorStop(0, "#e2bf82"); bg.addColorStop(1, "#c99a57"); } }
      ctx.fillStyle = bg || "#d6ac6a"; ctx.fillRect(0, 0, W, H);
      if (!ground) buildGround();
      const o = toScreen(-(G + MARGIN * 2) * TW / 2, -MARGIN * TH);
      if (ground) ctx.drawImage(ground, o.x, o.y, ground.width / GROUND_SCALE * cam.z, ground.height / GROUND_SCALE * cam.z);
      // ظلال سحب تمشي على الأرض
      for (const c of clouds) {
        const p = toScreen(c.x, c.y);
        const grd = ctx.createRadialGradient(p.x, p.y, 1, p.x, p.y, c.r * cam.z);
        if (grd) { grd.addColorStop(0, "rgba(20,30,10,0.13)"); grd.addColorStop(1, "rgba(20,30,10,0)"); ctx.fillStyle = grd; ctx.beginPath(); ctx.ellipse(p.x, p.y, c.r * cam.z, c.r * cam.z * 0.5, 0, 0, Math.PI * 2); ctx.fill(); }
      }
      // شبكة خفيفة وقت النقل/البناء
      if (ghost) {
        ctx.strokeStyle = "rgba(255,255,255,0.12)"; ctx.lineWidth = 1;
        for (let i = 0; i <= G; i++) {
          let a = toScreen(tileToWorld(i, 0).x, tileToWorld(i, 0).y), b = toScreen(tileToWorld(i, G).x, tileToWorld(i, G).y);
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
          a = toScreen(tileToWorld(0, i).x, tileToWorld(0, i).y); b = toScreen(tileToWorld(G, i).x, tileToWorld(G, i).y);
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        }
      }
      const list = items.filter((b) => b.id !== hidden);
      let inCamp = null;
      if (ghost) list.push(Object.assign({ ghost: true }, ghost));
      const units = opts.units ? opts.units() : [];          // المعركة: الجنود يتداخلون مع المباني بالعمق
      for (const u of units) list.push(u);
      const depth = (b) => (b.unit ? b.x + b.y : b.x + b.y + 2 * sz(b));
      list.sort((a, b) => depth(a) - depth(b) || a.x - b.x);
      if (opts.underlay) opts.underlay(ctx, api);
      if (selected != null && byId.has(selected) && selected !== hidden) {
        const b = byId.get(selected), fp = footprintScreen(b.x, b.y, sz(b));
        ctx.fillStyle = `rgba(255,236,150,${0.22 + 0.1 * Math.sin(performance.now() / 180)})`; pathPoly(fp); ctx.fill();
        ctx.strokeStyle = "#ffe08a"; ctx.lineWidth = 2; ctx.stroke();
      }
      for (const b of list) {
        if (b.unit) { const w = tileToWorld(b.x, b.y); b.draw(ctx, toScreen(w.x, w.y), cam.z); continue; }
        if (b.ghost) {
          const fp = footprintScreen(b.x, b.y, sizeOf(b.kind));
          ctx.fillStyle = b.ok ? "rgba(70,230,100,0.45)" : "rgba(240,60,60,0.5)"; pathPoly(fp); ctx.fill();
          ctx.strokeStyle = b.ok ? "#8cff9e" : "#ff8a8a"; ctx.lineWidth = 2; ctx.stroke();
          drawItem(b, { alpha: 0.88, links: b.kind === "wall" ? wallLinks(b) : null });
          drawArrows(fp);
        } else {
          drawItem(b, { links: b.kind === "wall" ? wallLinks(b) : null });
          ambient(b);
          if (b.kind === "army_camp" && !b.job) drawTroops(b, (inCamp || (inCamp = campTroops())).get(b.id) || []);
        }
      }
      walkAt = performance.now() / 1000;                     // ساعة مشي جنود المعسكر (مرة بكل إطار)
      for (const b of list) if (!b.ghost && !b.unit && b.job) drawProgress(b);
      if (armyState) {                                       // الثكنة تدرّب / المختبر يبحث ← شريط ووقت فوقها
        for (const b of list) {
          if (b.ghost || b.unit || b.job || b.level < 1) continue;
          if (b.kind === "barracks" && armyState.queue && armyState.queue.length) {
            const head = armyState.queue[0];
            const end = armyState.queue.reduce((t, q) => t + q.count * q.each, armyState.since);
            drawBar(b, armyState.since, armyState.since + head.each, "⚔️ " + fmtLeft(end - serverNow()), "#ffb347", "#ffe066");
          } else if (b.kind === "laboratory" && armyState.research) {
            const r = armyState.research;
            drawBar(b, r.start, r.end, "⚗️ " + fmtLeft(r.end - serverNow()), "#b45ff0", "#e7b9ff");
          }
        }
      }
      if (siegeState) {                                      // ورشة الحصار: الآلات الجاهزة جنبها + شريط الصنع
        for (const b of list) {
          if (b.ghost || b.unit || b.job || b.level < 1 || b.kind !== "siege_workshop" || b.id === hidden) continue;
          const parked = Object.entries(siegeState.machines || {}).flatMap(([k, n]) => Array(Math.min(n, 4)).fill(k)).slice(0, 4);
          const s = sizeOf(b.kind);
          parked.forEach((k, i) => {
            const w = tileToWorld(b.x + s + 0.35, b.y + 0.5 + i * (s - 0.6) / Math.max(1, parked.length - 1 || 1));
            const p = toScreen(w.x, w.y);
            figure(ctx, k, p.x, p.y, { scale: 0.62, seed: b.id + i, flip: true });
          });
          const q = siegeState.queue || [];
          if (q.length) drawBar(b, q[0].start, q[0].end, "🛠️ " + fmtLeft(q[q.length - 1].end - serverNow()), "#e8932c", "#ffd43b");
        }
      }
      for (const b of list) { const bb = !b.ghost && !b.unit && !b.job && bubbleOf(b); if (bb) drawBubble(bb); }
      if (opts.overlay) opts.overlay(ctx, api);
      drawParticles();
      if (selected != null && byId.has(selected) && selected !== hidden && !ghost) drawLabel(byId.get(selected));
    }
    function drawArrows(fp) {
      const t = (Math.sin(performance.now() / 220) + 1) * 3;
      ctx.fillStyle = "rgba(255,255,255,0.92)";
      fp.forEach((q, i) => {
        const n = fp[(i + 1) % 4], mx = (q.x + n.x) / 2, my = (q.y + n.y) / 2;
        const c = { x: (fp[0].x + fp[2].x) / 2, y: (fp[0].y + fp[2].y) / 2 };
        const dx = mx - c.x, dy = my - c.y, len = Math.hypot(dx, dy) || 1, ux = dx / len, uy = dy / len;
        const ax = mx + ux * (10 + t), ay = my + uy * (10 + t);
        ctx.beginPath(); ctx.moveTo(ax + ux * 9, ay + uy * 9); ctx.lineTo(ax - uy * 7, ay + ux * 7); ctx.lineTo(ax + uy * 7, ay - ux * 7); ctx.closePath(); ctx.fill();
      });
    }

    function loop(now) {
      const dt = Math.min(0.05, (now - last) / 1000);
      if (running && !paused && now - last >= 24) {              // ~40 إطار بالثانية بالكثير (بطارية الجوال)
        last = now; frame++;
        if (!drag && (Math.abs(cam.vx) > 0.01 || Math.abs(cam.vy) > 0.01)) {
          cam.x -= cam.vx / cam.z; cam.y -= cam.vy / cam.z; cam.vx *= 0.9; cam.vy *= 0.9; clampCam();
        }
        for (const c of clouds) { c.x += c.s * dt * 3; if (c.x > (G + MARGIN) * TW / 2 + c.r) c.x = -(G + MARGIN) * TW / 2 - c.r; }
        stepParticles();
        render();
      }
      requestAnimationFrame(loop);
    }

    // ─────────── اللمس ───────────
    const pointers = new Map();
    let drag = null, pinch = null;
    function local(e) { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
    function tileAt(sx, sy) { const w = toWorld(sx, sy); return worldToTile(w.x, w.y); }
    function hit(sx, sy) {
      for (const b of items) {                          // الفقاعات أول
        if (b.job) continue;
        const bb = bubbleOf(b);
        if (bb && Math.hypot(sx - bb.x, sy - bb.y) <= bb.r + 10) return { bubble: b };
      }
      const t = tileAt(sx, sy);
      const sorted = items.filter((b) => b.id !== hidden).sort((a, b) => (b.x + b.y + 2 * sz(b)) - (a.x + a.y + 2 * sz(a)));
      for (const b of sorted) { const s = sz(b); if (t.x >= b.x && t.x < b.x + s && t.y >= b.y && t.y < b.y + s) return { item: b }; }
      for (const b of sorted) {                         // الأجزاء العالية من المبنى (فوق أرضه)
        const g = geom(b), c = toScreen(g.center.x, g.center.y), w = g.w * cam.z;
        if (Math.abs(sx - c.x) < w * 0.3 && sy < c.y && sy > c.y - w * 0.75) return { item: b };
      }
      return null;
    }
    function onGhost(sx, sy) {
      if (!ghost) return false;
      const t = tileAt(sx, sy), s = sizeOf(ghost.kind);
      return t.x >= ghost.x - 0.6 && t.x < ghost.x + s + 0.6 && t.y >= ghost.y - 0.6 && t.y < ghost.y + s + 0.6;
    }
    canvas.addEventListener("pointerdown", (e) => {
      const p = local(e);
      pointers.set(e.pointerId, p);
      try { canvas.setPointerCapture(e.pointerId); } catch (_) { /* jsdom */ }
      cam.vx = cam.vy = 0;
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), z: cam.z }; drag = null;
      } else {
        const s = ghost ? sizeOf(ghost.kind) : 0;
        const t = tileAt(p.x, p.y);
        drag = { x: p.x, y: p.y, sx: p.x, sy: p.y, moved: false, ghost: onGhost(p.x, p.y), off: ghost ? { x: t.x - ghost.x - s / 2, y: t.y - ghost.y - s / 2 } : null, t: performance.now() };
      }
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId)) return;
      const p = local(e);
      pointers.set(e.pointerId, p);
      if (pinch && pointers.size >= 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, pinch.z * d / pinch.d);
        return;
      }
      if (!drag) return;
      if (!drag.moved && Math.hypot(p.x - drag.sx, p.y - drag.sy) > 7) drag.moved = true;
      if (!drag.moved) return;
      if (drag.ghost && ghost) {
        const t = tileAt(p.x, p.y), s = sizeOf(ghost.kind);
        const nx = clamp(Math.round(t.x - drag.off.x - s / 2), 0, G - s), ny = clamp(Math.round(t.y - drag.off.y - s / 2), 0, G - s);
        if (nx !== ghost.x || ny !== ghost.y) { ghost.x = nx; ghost.y = ny; ghost.ok = opts.fits ? opts.fits(ghost) : true; if (opts.onGhostMove) opts.onGhostMove(ghost); }
      } else {
        const dx = p.x - drag.x, dy = p.y - drag.y;
        cam.x -= dx / cam.z; cam.y -= dy / cam.z; cam.vx = dx; cam.vy = dy; clampCam();
      }
      drag.x = p.x; drag.y = p.y;
    });
    function end(e) {
      if (!pointers.has(e.pointerId)) return;
      pointers.delete(e.pointerId);
      if (pinch) { if (pointers.size < 2) pinch = null; drag = null; return; }
      if (drag && !drag.moved) tap(drag.sx, drag.sy);
      if (drag && drag.ghost) { cam.vx = cam.vy = 0; }
      drag = null;
    }
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); const p = local(e); zoomAt(p.x, p.y, cam.z * (e.deltaY < 0 ? 1.12 : 0.89)); }, { passive: false });
    function zoomAt(sx, sy, z) {
      const before = toWorld(sx, sy);
      cam.z = clamp(z, fitZoom() * 0.9, 2.4);
      const after = toWorld(sx, sy);
      cam.x += before.x - after.x; cam.y += before.y - after.y; clampCam();
    }
    function tap(sx, sy) {
      if (ghost) {                                       // وقت البناء/النقل: الضغط على مكان ← ينقل المبنى له
        const t = tileAt(sx, sy), s = sizeOf(ghost.kind);
        if (onGhost(sx, sy)) return;
        const nx = clamp(Math.floor(t.x - s / 2 + 0.5), 0, G - s), ny = clamp(Math.floor(t.y - s / 2 + 0.5), 0, G - s);
        ghost.x = nx; ghost.y = ny; ghost.ok = opts.fits ? opts.fits(ghost) : true;
        if (opts.onGhostMove) opts.onGhostMove(ghost);
        return;
      }
      if (opts.onTapTile && opts.onTapTile(tileAt(sx, sy), { x: sx, y: sy })) return;     // المعركة: إنزال الجنود
      const h = hit(sx, sy);
      if (h && h.bubble) { if (opts.onCollect) opts.onCollect(h.bubble); return; }
      if (h && h.item) { if (opts.onTap) opts.onTap(h.item); return; }
      if (opts.onTapEmpty) opts.onTapEmpty();
    }

    document.addEventListener("visibilitychange", () => { running = !document.hidden; last = performance.now(); });
    if (window.ResizeObserver) new ResizeObserver(resize).observe(canvas);
    window.addEventListener("resize", resize);
    resize();
    requestAnimationFrame(loop);

    // ─────────── الواجهة البرمجية ───────────
    const api = {
      setData(list, now) {
        const old = byId;
        items = list.map((b) => Object.assign({}, b, { t0: now, fx: (old.get(b.id) || {}).fx }));
        byId = new Map(items.map((b) => [b.id, b]));
        wallAt = new Map(items.filter((b) => b.kind === "wall").map((b) => [b.x + "," + b.y, b.id]));
      },
      setClock(fn) { serverNow = fn; },
      setArmy(list, state) { troops = list || []; armyState = state || null; },
      setSiege(state) { siegeState = state || null; },
      get troopCount() { return troops.length; },
      setHelpers(h) { if (h.sizeOf) sizeOf = h.sizeOf; if (h.nameOf) nameOf = h.nameOf; Object.assign(opts, h); },
      select(id) { selected = id; selectT = performance.now(); },
      get selected() { return selected; },
      ghost(g) { ghost = g ? Object.assign({}, g) : null; if (ghost) ghost.ok = opts.fits ? opts.fits(ghost) : true; return ghost; },
      getGhost() { return ghost; },
      hide(id) { hidden = id; },
      screenOf(id) {
        const b = byId.get(id) || (ghost && ghost.id === id ? ghost : null);
        if (!b) return null;
        const g = geom(b), c = toScreen(g.center.x, g.center.y);
        return { x: c.x, y: c.y, top: c.y - g.w * cam.z * 0.5 };
      },
      bubbleScreen(id) { const b = byId.get(id); const bb = b && bubbleOf(b); return bb ? { x: bb.x, y: bb.y } : null; },
      tileScreen(x, y) { const w = tileToWorld(x, y); return toScreen(w.x, w.y); },
      centerOn(x, y, s) { const w = tileToWorld(x + (s || 0) / 2, y + (s || 0) / 2); cam.x = w.x; cam.y = w.y; clampCam(); },
      effect(id, kind) {
        const b = byId.get(id);
        if (!b) return;
        const g = geom(b), c = toScreen(g.center.x, g.center.y), w = g.w * cam.z;
        b.fx = b.fx || {};
        b.fx.pop = performance.now();
        if (kind === "build" || kind === "move") spawn("dust", c.x, c.y, 18);
        if (kind === "upgrade") { spawn("dust", c.x, c.y, 10); spawn("spark", c.x, c.y - w * 0.3, 12); }
        if (kind === "done") { spawn("confetti", c.x, c.y - w * 0.4, 46); spawn("spark", c.x, c.y - w * 0.3, 20); rings.push({ x: c.x, y: c.y, life: 0 }); }
        if (kind === "collect") spawn("spark", c.x, c.y - w * 0.5, 14, opts.producesOf && opts.producesOf(b.kind) === "elixir" ? "#e3a8ff" : "#ffe066");
        if (kind === "cancel") spawn("smoke", c.x, c.y - w * 0.3, 8, "rgba(120,120,120,0.4)");
      },
      floatText(id, text, color, big) {
        const p = api.screenOf(id);
        if (p) floats.push({ x: p.x, y: p.top - 10, text, color: color || "#fff", life: 0, big });
      },
      resize,
      // ─── للمعركة (battle.js) ───
      pause(v) { paused = !!v; last = performance.now(); },
      troopImage(kind) { const im = troopImages[kind]; return im && im.complete && im.naturalWidth ? im : null; },
      troopHeight(kind) { return TH * 1.9 * cam.z * (TROOP_H[kind] || 1); },
      figure(c, kind, x, y, o) { return figure(c, kind, x, y, o); },   // رسم جندي بهيكل المشي (للمعركة)
      stride: STRIDE,
      topOf(id) { const b = byId.get(id); return b ? spriteTop(b) : null; },
      footprint(x, y, s) { return footprintScreen(x, y, s); },
      spawnAt(type, x, y, n, color) { spawn(type, x, y, n, color); },
      ring(x, y) { rings.push({ x, y, life: 0 }); },
      floatAt(x, y, text, color, big) { floats.push({ x, y, text, color: color || "#fff", life: 0, big }); },
      bar(x, y, pct, c0, w) {                              // شريط صحة صغير
        const bw = w || 34, bh = 5;
        ctx.fillStyle = "rgba(10,8,6,0.75)"; roundRect(x - bw / 2 - 1.5, y - 1.5, bw + 3, bh + 3, 3); ctx.fill();
        ctx.fillStyle = c0 || (pct > 0.5 ? "#69db7c" : pct > 0.25 ? "#ffd43b" : "#ff6b6b");
        roundRect(x - bw / 2, y, Math.max(1, bw * clamp(pct, 0, 1)), bh, 2.5); ctx.fill();
      },
      get zoom() { return cam.z; },
      stats() { return { items: items.length, particles: particles.length, zoom: cam.z, ghost: !!ghost }; },
    };
    return api;
  }

  window.ZKVillage = { create, TW, TH };
})();
