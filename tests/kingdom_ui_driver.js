// مشغّل واجهة «مملكة زينا» الحقيقية (index.html + village.js + app.js) داخل jsdom ضد سيرفر اختبار حقيقي.
// يستخدمه tests/test_kingdom_ui.py — يضغط فعلياً (أحداث pointer على الـcanvas وأزرار) ويرجع النتائج JSON.
// env: ZK_URL (…/zk/) • ZK_INIT (initData موقّعة) • JSDOM_DIR • ZK_SCENARIO (create | village | errors | army | battle | siege | defense | snapshot)
//      ZK_FOCUS=x,y • ZK_ZOOM=عدد ضغطات التكبير • ZK_SNAPSHOT=ملف.png (اختياري: رسم حقيقي بـ@napi-rs/canvas بدل الوهمي — لمراجعة الشكل بالعين)
"use strict";
const path = require("path");
const fs = require("fs");
const { JSDOM } = require(path.join(process.env.JSDOM_DIR, "jsdom"));

const BASE = process.env.ZK_URL, INIT = process.env.ZK_INIT, SCENARIO = process.env.ZK_SCENARIO || "create";
const SNAP = process.env.ZK_SNAPSHOT || "";
const STATIC = path.join(__dirname, "..", "zina", "kingdom", "static");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const W = 390, H = 780;
let ERRORS = [];

async function until(fn, what, ms = 5000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = fn();
    if (v) return v;
    if (Date.now() > end) throw new Error("timeout: " + what + (global.DBG ? " " + global.DBG() : ""));
    await sleep(20);
  }
}

function mockCanvas(w) {
  // jsdom ما فيه canvas: سياق وهمي يقبل كل الأوامر (والتدرجات ترجع كائن فيه addColorStop)
  const stub = { addColorStop() {} };
  const ctx = new Proxy({}, { get(t, k) {
    if (k in t) return t[k];
    if (k === "createLinearGradient" || k === "createRadialGradient" || k === "createPattern") return () => stub;
    if (k === "measureText") return (s) => ({ width: String(s).length * 7 });
    return () => {};
  }, set(t, k, v) { t[k] = v; return true; } });
  w.HTMLCanvasElement.prototype.getContext = () => ctx;
}

function realCanvas(w) {
  const napi = require(path.join(process.env.JSDOM_DIR, "@napi-rs", "canvas"));
  const backs = new WeakMap();
  const backing = (el) => {
    let b = backs.get(el);
    const cw = Math.max(1, el.width | 0), ch = Math.max(1, el.height | 0);
    if (!b || b.width !== cw || b.height !== ch) { b = napi.createCanvas(cw, ch); backs.set(el, b); }
    return b;
  };
  w.HTMLCanvasElement.prototype.getContext = function () {
    const el = this;
    return new Proxy({}, {
      get(_t, k) {
        const c = backing(el).getContext("2d");
        if (k === "drawImage") return (img, ...a) => c.drawImage(img instanceof w.HTMLCanvasElement ? backing(img) : (img.__napi || img), ...a);
        const v = c[k];
        return typeof v === "function" ? v.bind(c) : v;
      },
      set(_t, k, v) { backing(el).getContext("2d")[k] = v; return true; },
    });
  };
  w.Image = class {
    constructor() { this.complete = false; this.naturalWidth = 0; }
    set src(u) {
      const file = path.join(STATIC, "img", String(u).split("/").pop());
      fs.promises.readFile(file).then((buf) => napi.loadImage(buf)).then((im) => {
        this.__napi = im; this.naturalWidth = im.width; this.naturalHeight = im.height; this.complete = true;
        if (this.onload) this.onload();
      }).catch(() => { if (this.onerror) this.onerror(); });
    }
  };
  return (file, id) => fs.writeFileSync(file, backing(w.document.getElementById(id || "village")).toBuffer("image/png"));
}

async function main() {
  let html = await (await fetch(BASE)).text();
  html = html.replace(/<script[\s\S]*?<\/script>/g, "");             // نشغّل السكربتات بأنفسنا (بدون telegram.org)
  const dom = new JSDOM(html, { url: BASE, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  w.fetch = (u, o) => fetch(new URL(u, BASE), o);
  const haptics = [];
  w.Telegram = { WebApp: { initData: INIT, ready() {}, expand() {}, setHeaderColor() {}, setBackgroundColor() {},
    HapticFeedback: { impactOccurred: (k) => haptics.push(k), notificationOccurred: (k) => haptics.push(k) } } };
  const save = SNAP ? realCanvas(w) : (mockCanvas(w), null);
  if (SNAP) w.devicePixelRatio = 2;
  w.HTMLElement.prototype.getBoundingClientRect = function () {
    return { width: W, height: H, top: 0, left: 0, right: W, bottom: H, x: 0, y: 0 };
  };
  w.HTMLCanvasElement.prototype.setPointerCapture = () => {};
  w.ResizeObserver = class { observe() {} };
  const errors = [];
  w.console.error = (...a) => errors.push(a.map((x) => String(x && x.stack || x)).join(" "));
  w.addEventListener("error", (e) => errors.push(String(e.message)));
  w.addEventListener("unhandledrejection", (e) => errors.push(String(e.reason)));
  w.eval(fs.readFileSync(path.join(STATIC, "village.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(STATIC, "army.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(STATIC, "battle.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(STATIC, "siege.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(STATIC, "vip.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(STATIC, "app.js"), "utf8"));

  const $ = (id) => d.getElementById(id);
  global.DBG = () => JSON.stringify({ boot: $("boot-text").textContent, screens: ["boot", "create", "game"].filter((s) => !$(s).classList.contains("hidden")) });
  const visible = (id) => $(id) && !$(id).classList.contains("hidden");
  const click = (el) => el.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  const PE = w.PointerEvent || w.MouseEvent;
  const pointer = (type, x, y, id = 1, canvas = "village") => {
    const e = new PE(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, pointerId: id });
    if (e.pointerId === undefined) Object.defineProperty(e, "pointerId", { value: id });
    $(canvas).dispatchEvent(e);
  };
  const tapAt = async (p, canvas) => { pointer("pointerdown", p.x, p.y, 1, canvas); await sleep(30); pointer("pointerup", p.x, p.y, 1, canvas); await sleep(30); };
  const dragFrom = async (a, b) => {
    pointer("pointerdown", a.x, a.y);
    for (let i = 1; i <= 8; i++) { pointer("pointermove", a.x + (b.x - a.x) * i / 8, a.y + (b.y - a.y) * i / 8); await sleep(15); }
    pointer("pointerup", b.x, b.y); await sleep(30);
  };
  const S = () => w.ZK.state();
  const V = () => w.zkVillage;
  const res = () => Object.fromEntries([...d.querySelectorAll("#hud .res")].map((el) => [el.dataset.res, el.querySelector(".val").textContent]));
  const toastText = () => (visible("toast") ? $("toast").textContent : "");
  const waitToast = (txt, what) => until(() => toastText().includes(txt) && toastText(), what || "toast " + txt);
  const byKind = (kind) => S().k.buildings.filter((b) => b.kind === kind);
  const act = (name) => d.querySelector(`#p-actions [data-act="${name}"]`);
  const out = { scenario: SCENARIO, errors, haptics };
  ERRORS = errors;

  await until(() => (visible("create") || visible("game")) && (visible("create") || S().k) || ($("boot-text").textContent.includes("❌") && "x"), "first screen");

  if (SCENARIO === "create") {
    out.createVisible = visible("create");
    const input = $("c-name");
    input.value = "زينا"; input.dispatchEvent(new w.Event("input", { bubbles: true }));
    await until(() => $("c-hint").classList.contains("bad"), "reserved hint");
    out.reservedHint = $("c-hint").textContent; out.goDisabledBad = $("c-go").disabled;
    input.value = "مملكة الصقور"; input.dispatchEvent(new w.Event("input", { bubbles: true }));
    await until(() => $("c-hint").classList.contains("ok"), "ok hint");
    out.okHint = $("c-hint").textContent;
    click($("c-go"));
    await until(() => visible("game"), "game after create");
    out.hudName = $("k-name").textContent; out.castle = $("k-castle").textContent;
    out.builders = $("k-builders").textContent; out.res = res();
    out.kinds = S().k.buildings.map((b) => b.kind);
    out.tip = visible("tip") ? $("tip-text").textContent : "";
    out.toast = toastText();
    // ضغطة على القلعة (فعلية على الـcanvas) ← لوحة القلعة
    const castle = byKind("castle")[0];
    await tapAt(V().screenOf(castle.id));
    await until(() => visible("panel"), "castle panel");
    out.panelName = $("p-name").textContent; out.panelLevel = $("p-level").textContent;
    out.panelActions = [...d.querySelectorAll("#p-actions [data-act]")].map((b) => b.dataset.act);
    click(act("upgrade"));
    await until(() => visible("sheet") && $("u-go"), "upgrade sheet");
    out.upgradeWhy = $("u-why") ? $("u-why").textContent : null; out.upgradeDisabled = $("u-go").disabled;
    click($("sheet-close"));
  }

  if (SCENARIO === "village") {
    out.gameDirect = visible("game");
    if (process.env.ZK_ADVANCE) {                       // يطلب من سيرفر الاختبار تقديم الساعة ثم يحدّث
      await fetch(process.env.ZK_ADVANCE, { method: "POST" });
      await w.ZK.refresh();
    }
    out.res = res();
    const mine = byKind("gold_mine")[0];
    out.bubble = !!V().bubbleScreen(mine.id);
    const goldBefore = S().k.res.gold;
    await tapAt(V().bubbleScreen(mine.id));
    await until(() => S().k.res.gold > goldBefore, "gold collected", 4000);
    out.goldAfterCollect = S().k.res.gold; out.goldBefore = goldBefore; out.hudGold = res().gold;
    out.tipAfterCollect = visible("tip") ? $("tip-text").textContent : "";
    out.particles = V().stats().particles;

    // المتجر ← خزينة الذهب ← وضع البناء ← تأكيد
    click($("btn-shop"));
    await until(() => visible("sheet") && d.querySelector(".card[data-kind]"), "shop");
    out.tabs = [...d.querySelectorAll(".tab")].map((t) => t.textContent);
    out.cards = [...d.querySelectorAll(".card[data-kind]")].map((c) => ({ kind: c.dataset.kind, count: c.querySelector(".count").textContent, locked: c.classList.contains("locked") }));
    click(d.querySelector('.tab[data-tab="defense"]'));
    await until(() => d.querySelector('.card[data-kind="wall"]'), "defense tab");
    out.wallLocked = d.querySelector('.card[data-kind="wall"]').classList.contains("locked");
    out.wallLock = d.querySelector('.card[data-kind="wall"] .lock').textContent;
    click(d.querySelector('.tab[data-tab="resources"]'));
    await until(() => d.querySelector('.card[data-kind="gold_storage"]'), "resources tab");
    click(d.querySelector('.card[data-kind="gold_storage"]'));
    await until(() => visible("placebar") && V().getGhost(), "placement");
    out.placeTitle = $("pb-title").textContent; out.ghostOk = V().getGhost().ok;
    out.dockHidden = !visible("dock");
    const before = byKind("gold_storage").length;
    click($("pb-ok"));
    await until(() => byKind("gold_storage").length > before, "built");
    out.buildToast = await waitToast("بدأ بناء");
    const storage = byKind("gold_storage")[0];
    out.storageJob = storage.job; out.storageLevel = storage.level;
    out.panelAfterBuild = visible("panel") ? $("p-level").textContent : null;
    out.panelStatus = $("p-status").textContent;
    // إنهاء فوري بالجواهر
    const gemsBefore = S().k.res.gems;
    click(act("speedup"));
    await until(() => $("s-go"), "speedup sheet");
    click($("s-go"));
    await until(() => byKind("gold_storage")[0].level === 1, "speedup done");
    out.doneToast = await waitToast("اكتمل");
    out.gemsSpent = gemsBefore - S().k.res.gems;
    out.capGold = S().k.cap.gold;

    // نقل: سحب المبنى (أحداث pointer حقيقية) ثم ✓
    const st = byKind("gold_storage")[0];
    click(act("move"));
    await until(() => visible("placebar") && V().getGhost(), "move mode");
    const from = V().screenOf(st.id) || V().tileScreen(st.x + 1.5, st.y + 1.5);
    const g0 = { x: V().getGhost().x, y: V().getGhost().y };
    const to = V().tileScreen(st.x + 1.5 + 4, st.y + 1.5 + 4);
    await dragFrom(from, to);
    out.ghostMoved = { from: g0, to: { x: V().getGhost().x, y: V().getGhost().y }, ok: V().getGhost().ok };
    click($("pb-ok"));
    await until(() => byKind("gold_storage")[0].x !== st.x || byKind("gold_storage")[0].y !== st.y, "moved on server");
    out.movedTo = { x: byKind("gold_storage")[0].x, y: byKind("gold_storage")[0].y };
    // تدوير
    await until(() => act("rotate"), "rotate button");
    click(act("rotate"));
    await until(() => byKind("gold_storage")[0].rot === 1, "rotated");
    out.rotated = byKind("gold_storage")[0].rot;

    // عائق: ضغطة ← إزالة ← تسريع ← جواهر
    const obstacle = S().k.buildings.find((b) => ["palms", "rock", "bush"].includes(b.kind));
    V().centerOn(obstacle.x, obstacle.y, 2);
    await sleep(60);
    await tapAt(V().screenOf(obstacle.id));
    await until(() => visible("panel") && act("clear"), "obstacle panel");
    out.obstaclePanel = $("p-info").textContent;
    click(act("clear"));
    await until(() => (S().k.buildings.find((b) => b.id === obstacle.id) || {}).job === "clear", "clearing");
    const gemsMid = S().k.res.gems;
    click(act("speedup")); await until(() => $("s-go"), "speedup obstacle"); click($("s-go"));
    await until(() => !S().k.buildings.some((b) => b.id === obstacle.id), "obstacle gone");
    out.obstacleGems = S().k.res.gems - gemsMid;
    out.clearToast = await waitToast("انشالت");

    // السجل
    click($("btn-log"));
    await until(() => d.querySelector(".log li i"), "log");
    out.log = [...d.querySelectorAll(".log li span")].map((s) => s.textContent);
    click($("sheet-close"));
    // ضغطة على مكان فاضي ← تسكير اللوحة
    await tapAt({ x: 5, y: H - 5 });
    out.panelClosed = !visible("panel");
  }

  if (SCENARIO === "errors") {
    // 1) مكان محجوز: نحط الشبح فوق القلعة ونضغط ✓ ← رسالة بدون طلب
    const castle = byKind("castle")[0];
    click($("btn-shop"));
    await until(() => d.querySelector('.card[data-kind="cannon"]') || (click(d.querySelector('.tab[data-tab="defense"]')), false), "defense cards");
    click(d.querySelector('.card[data-kind="cannon"]'));
    await until(() => V().getGhost(), "cannon ghost");
    await tapAt(V().tileScreen(castle.x + 2, castle.y + 2));
    out.ghostOnCastle = V().getGhost().ok;
    click($("pb-ok"));
    out.blockedText = $("pb-sub").textContent;
    // 2) رفض من السيرفر: جهاز ثاني بنى مدفعين (كل العمّال والحد) قبل ما يضغط ✓ هنا
    const sizeOf = (kind) => (S().kinds[kind] || S().obst[kind]).size;
    const taken = (x, y, s, extra) => [...S().k.buildings, ...extra].some((b) => { const bs = sizeOf(b.kind); return x < b.x + bs && b.x < x + s && y < b.y + bs && b.y < y + s; });
    const spots = [];
    for (let y = 0; y <= 29 && spots.length < 3; y++) for (let x = 0; x <= 29 && spots.length < 3; x++) {
      if (!taken(x, y, 3, spots.map((p) => ({ kind: "cannon", x: p.x, y: p.y })))) spots.push({ x, y });
    }
    out.freeFound = spots.length === 3;
    let other;
    for (const [i, p] of spots.slice(0, 2).entries()) {
      other = await fetch(new URL("api/build", BASE), { method: "POST", headers: { "Content-Type": "application/json", "X-Init-Data": INIT },
        body: JSON.stringify({ rid: "other-device-000" + i, kind: "cannon", x: p.x, y: p.y }) });
    }
    Object.assign(V().getGhost(), { x: spots[2].x, y: spots[2].y, ok: true });
    out.otherDevice = (await other.json()).ok;
    $("toast").classList.add("hidden");
    click($("pb-ok"));
    out.refusal = await until(() => toastText().startsWith("❌") && toastText(), "refusal toast");
    click($("pb-cancel"));
    out.backToView = visible("dock") && !visible("placebar");
  }

  if (SCENARIO === "army") {
    // الجيش (المرحلة 2): كل شي بضغطات فعلية على شاشة الجيش ولوحة الثكنة — والسيرفر هو اللي يحسب
    const A = () => S().k.army;
    const q = (sel) => d.querySelector("#sheet-body " + sel);
    const qa = (sel) => [...d.querySelectorAll("#sheet-body " + sel)];
    const advance = async (sec) => { await fetch(process.env.ZK_ADVANCE + "?s=" + sec, { method: "POST" }); await w.ZK.refresh(); };
    click($("btn-army"));
    await until(() => q(".army"), "army sheet");
    out.armyTabs = qa("[data-atab]").map((b) => b.textContent);
    out.capText = q(".a-cap-top span").textContent;
    out.cards = qa(".tcard").map((c) => c.dataset.troop);
    out.lockedCards = qa(".tcard.locked").map((c) => c.dataset.troop);
    out.giantLock = q('.tcard[data-troop="giant"] .lock').textContent;
    out.cardArt = qa(".tcard .t-art").filter((el) => el.style.backgroundImage.includes("troop_")).length;
    const elixir0 = S().k.res.elixir;
    click(q('.tcard[data-troop="warrior"]'));                          // ضغطة على البطاقة = جندي واحد
    await until(() => A().queued === 1 && q(".q-item"), "warrior queued");
    out.elixirSpent = elixir0 - S().k.res.elixir;
    click(q('[data-aact="train5"][data-troop="archer"]'));
    await until(() => A().queue.length === 2 && qa(".q-item").length === 2, "archers queued");
    out.queueRows = qa(".q-item b").map((b) => b.textContent);
    out.queueTime = q(".q-item.head .q-time").textContent;
    click(qa(".q-x")[1]);                                              // إلغاء الرماة ← استرجاع
    await waitToast("انلغى", "untrain toast");
    out.untrainToast = toastText();
    await until(() => A().queue.length === 1, "queue after untrain");
    await advance(25);
    await until(() => A().troops.warrior.count === 1 && q(".chip"), "warrior ready");
    out.readyToast = toastText();
    out.villageTroops = V().troopCount;
    click(q('.c-x[data-troop="warrior"]'));                            // أول ضغطة تطلب تأكيد
    await until(() => q(".c-x.armed"), "dismiss armed");
    out.armed = q(".c-x.armed").textContent;
    click(q(".c-x.armed"));
    await until(() => A().troops.warrior.count === 0 && !q(".chip"), "dismissed");
    // المختبر
    click(q('[data-atab="lab"]'));
    await until(() => q(".lab-list"), "lab tab");
    out.labButtons = Object.fromEntries(qa('[data-aact="research"]').map((b) => [b.dataset.troop, b.disabled ? b.textContent : "ok"]));
    click(q('[data-aact="research"][data-troop="warrior"]'));
    await until(() => A().research && q(".a-research"), "research started");
    out.researchToast = toastText();
    click(q('[data-aact="speedup_research"]'));
    await until(() => A().troops.warrior.level === 2, "research done");
    await until(() => toastText().includes("مستوى 2"), "research toast");
    out.researchDoneToast = toastText();
    // التشكيلات
    click(q('[data-atab="presets"]'));
    await until(() => q(".preset"), "presets tab");
    click(q('[data-aact="edit"][data-slot="0"]'));
    await until(() => q("#ed-name"), "editor");
    for (let i = 0; i < 3; i++) { click(q('[data-aact="ed+"][data-troop="warrior"]')); await sleep(20); }
    q("#ed-name").value = "هجوم سريع";
    click(q('[data-aact="ed-save"]'));
    await until(() => A().presets.length === 1 && q('[data-aact="train_preset"]'), "preset saved");
    out.preset = A().presets[0];
    click(q('[data-aact="train_preset"][data-slot="0"]'));
    await until(() => A().queued === 3, "preset queued");
    out.presetToast = toastText();
    click(q('[data-atab="train"]'));
    await until(() => q('[data-aact="speedup_train"]'), "speedup btn");
    const gems0 = S().k.res.gems;
    click(q('[data-aact="speedup_train"]'));
    await until(() => A().troops.warrior.count === 3 && A().queue.length === 0, "speedup train");
    out.trainGems = gems0 - S().k.res.gems;
    click($("sheet-close"));
    // لوحة الثكنة بالقرية (ضغطة على الـcanvas)
    const barracks = byKind("barracks")[0];
    await tapAt(V().screenOf(barracks.id));
    await until(() => visible("panel") && act("army_train"), "barracks panel");
    out.barracksInfo = $("p-info").textContent;
    click(act("army_train"));
    await until(() => q(".army"), "army from panel");
    click($("sheet-close"));
    click($("btn-log"));
    await until(() => d.querySelector("#sheet-body .log li"), "log");
    out.log = [...d.querySelectorAll("#sheet-body .log li span")].map((x) => x.textContent);
  }

  if (SCENARIO === "battle") {
    // الهجوم والدفاع (المرحلة 3): بحث ← إنزال بالضغط على قرية الخصم ← هجوم ← تشغيل المعركة ← النتيجة ← التقارير والإعادة
    const q = (sel) => d.querySelector("#sheet-body " + sel);
    const qa = (sel) => [...d.querySelectorAll("#sheet-body " + sel)];
    const BV = () => w.zkBattleView;
    const shot = (tag) => { if (save) save(SNAP.replace(/\.png$/, `_${tag}.png`), "bcanvas"); };
    out.pvp0 = S().k.pvp;
    out.hudPvp = $("k-pvp").textContent;
    click($("btn-attack"));
    await until(() => q(".battle-sheet"), "attack sheet");
    out.attackSheet = q(".battle-sheet").textContent;
    const gold0 = S().k.res.gold;
    click(q('[data-bact="find"]'));
    await until(() => visible("battle") && w.ZKBattle.mode === "plan", "plan screen");
    out.enemy = $("b-name").textContent;
    out.enemySub = $("b-sub").textContent;
    out.loot = $("b-loot").textContent;
    out.scoutCost = gold0 - S().k.res.gold;
    out.gameHidden = !visible("game");
    out.chips = [...d.querySelectorAll("#b-troops [data-troop]")].map((c) => c.dataset.troop);
    out.goDisabled0 = $("b-go").disabled;
    const scout = w.ZKBattle.state().scout;
    const castle = scout.buildings.find((b) => b.kind === "castle");
    await tapAt(BV().tileScreen(castle.x + 2, castle.y + 2), "bcanvas");          // فوق القلعة ← ممنوع
    await waitToast("المنطقة الحمراء", "zone toast");
    out.zoneToast = toastText();
    const sp = w.ZKBattle._spot();
    for (let i = 0; i < 3; i++) await tapAt(BV().tileScreen(sp.x, sp.y), "bcanvas");
    out.placed = w.ZKBattle.state().placed.length;
    click(d.querySelector('#b-troops [data-troop="archer"]'));
    click($("b-multi"));                                                         // ×5 بكل ضغطة
    await tapAt(BV().tileScreen(sp.x, sp.y), "bcanvas");
    out.placedMulti = w.ZKBattle.state().placed.map((p) => p[0]);
    click($("b-undo"));
    out.afterUndo = w.ZKBattle.state().placed.length;
    out.goText = $("b-go").textContent;
    out.chipCounts = [...d.querySelectorAll("#b-troops .c-n")].map((c) => c.textContent);
    await sleep(300);
    shot("plan");
    click($("b-go"));
    await until(() => w.ZKBattle.mode === "play", "play");
    out.playing = visible("b-play") && !visible("b-bar");
    await sleep(Number(process.env.ZK_MID || 1500));
    out.midClock = $("b-clock").textContent;
    shot("mid");
    click($("b-speed"));
    out.speed = $("b-speed").textContent;
    click($("b-skip"));
    await until(() => q(".result"), "result", 15000);
    await sleep(300);
    shot("end");
    out.result = q(".result h2").textContent;
    out.resultText = q(".result").textContent;
    out.finalPct = $("b-pct").textContent;
    out.starsOn = d.querySelectorAll("#b-stars i.on").length;
    out.armyAfter = Object.fromEntries(Object.entries(S().k.army.troops).map(([k, v]) => [k, v.count]));
    click(q('[data-bact="again"]'));                                              // نشوفها مرة ثانية (محلياً)
    await until(() => w.ZKBattle.mode === "play" && !q(".result"), "again");
    click($("b-skip"));
    await until(() => q(".result"), "result again", 15000);
    click(q('[data-bact="home"]'));
    await until(() => visible("game") && !visible("battle"), "back home");
    click($("btn-attack"));
    await until(() => q('[data-bact="reports"]'), "attack sheet 2");
    click(q('[data-bact="reports"]'));
    await until(() => q(".reps li"), "reports");
    out.reports = qa(".rep-main b").map((b) => b.textContent);
    click(q('[data-bact="replay"]'));
    await until(() => w.ZKBattle.mode === "play" && visible("battle"), "replay");
    click($("b-skip"));
    await until(() => q(".result"), "replay result", 15000);
    out.replayResult = q(".result h2").textContent;
    out.replayPct = $("b-pct").textContent;
    click(q('[data-bact="home"]'));
    await until(() => visible("game"), "home 2");
    click($("btn-log"));
    await until(() => d.querySelector("#sheet-body .log li"), "log");
    out.log = [...d.querySelectorAll("#sheet-body .log li span")].map((x) => x.textContent);
  }

  if (SCENARIO === "siege") {
    // ورشة الحصار + VIP: لوحة الورشة ← صنع ← إلغاء ← تسريع ← الهجوم بآلة (حدها وحدة) ← درع الرمال مقفل ← VIP ← الفاتورة
    const q = (sel) => d.querySelector("#sheet-body " + sel);
    const qa = (sel) => [...d.querySelectorAll("#sheet-body " + sel)];
    const BV = () => w.zkBattleView;
    const advance = async (sec) => { await fetch(process.env.ZK_ADVANCE + "?s=" + sec, { method: "POST" }); await w.ZK.refresh(); };
    const ws = byKind("siege_workshop")[0];
    await tapAt(V().screenOf(ws.id));
    await until(() => visible("panel") && act("siege_open"), "workshop panel");
    out.wsInfo = $("p-info").textContent;
    click(act("siege_open"));
    await until(() => q(".siege .tcard"), "siege sheet");
    out.cards = qa(".tcard").map((c) => c.dataset.machine);
    out.locked = qa(".tcard.locked").map((c) => c.dataset.machine);
    out.cardArt = qa(".tcard .t-art").filter((el) => el.style.backgroundImage.includes("troop_")).length;
    const gold0 = S().k.res.gold;
    click(q('.tcard[data-machine="catapult"]'));
    await until(() => S().k.siege.queue.length === 1 && q(".q-item"), "catapult queued");
    out.goldSpent = gold0 - S().k.res.gold;
    click(q('.tcard[data-machine="catapult"]'));
    await until(() => S().k.siege.queue.length === 2 && qa(".q-item").length === 2, "second catapult");
    click(q('.tcard[data-machine="catapult"]'));                    // الورشة مليانة ← رفض بالواجهة
    await waitToast("الورشة", "full toast");
    out.fullToast = toastText();
    click(qa('[data-gact="cancel"]')[1]);
    await until(() => S().k.siege.queue.length === 1, "cancelled");
    await waitToast("انلغى", "cancel toast");
    out.cancelToast = toastText();
    click(q('[data-gact="speedup"]'));
    await until(() => S().k.siege.machines.catapult === 1, "speedup");
    await waitToast("جاهز", "ready toast");
    out.readyToast = toastText();
    out.ready = q(".a-ready") ? q(".a-ready").textContent : "";
    $("sheet-close").click();
    click($("btn-attack"));
    await until(() => q(".battle-sheet"), "attack sheet");
    out.attackSheet = q(".battle-sheet").textContent;
    click(q('[data-bact="find"]'));
    await until(() => visible("battle") && w.ZKBattle.mode === "plan", "plan");
    out.chips = [...d.querySelectorAll("#b-troops [data-troop]")].map((c) => c.dataset.troop);
    out.machineChip = !!d.querySelector('#b-troops .b-chip.machine[data-troop="catapult"]');
    out.wardText = $("b-ward").textContent;
    out.hawk = w.ZKBattle.state().scout.hawk;
    click($("b-ward"));                                              // مو VIP ← يفتح شاشة VIP
    await until(() => q(".vip"), "vip sheet from ward");
    out.vipSheet = q(".vip").textContent;
    out.vipPlans = qa("[data-vact=buy]").map((b) => b.dataset.plan);
    w.Telegram.WebApp.openInvoice = (link, cb) => { out.invoice = link; cb("cancelled"); };
    click(q('[data-vact="buy"][data-plan="vip30"]'));
    await until(() => out.invoice, "invoice");
    $("sheet-close").click();
    click(d.querySelector('#b-troops [data-troop="catapult"]'));
    const sp = w.ZKBattle._spot();
    await tapAt(BV().tileScreen(sp.x, sp.y), "bcanvas");
    await tapAt(BV().tileScreen(sp.x, sp.y), "bcanvas");
    out.placed = w.ZKBattle.state().placed.map((p) => p[0]);
    click($("b-go"));
    await until(() => w.ZKBattle.mode === "play", "play");
    click($("b-speed")); click($("b-speed"));                       // ×4 لين يرمي أول صخرة
    out.rocks = await until(() => (w.ZKBattle.state().play.shots || []).filter((x) => x.kind === "rock").length, "rock", 20000);
    click($("b-skip"));
    await until(() => q(".result"), "result", 15000);
    out.resultText = q(".result").textContent;
    out.machinesAfter = S().k.siege.machines;
    click(q('[data-bact="home"]'));
    await until(() => visible("game"), "home");
    out.vipChip = $("btn-vip").textContent;
    await advance(0);
  }

  if (SCENARIO === "defense") {
    // المدافع يفتح بعد ما انهجم عليه: تنبيه + شارة ← التقارير ← إعادة الهجوم عليه ← الشارة تختفي
    const q = (sel) => d.querySelector("#sheet-body " + sel);
    const qa = (sel) => [...d.querySelectorAll("#sheet-body " + sel)];
    await waitToast("انهجم عليك", "raid toast");
    out.raidToast = toastText();
    out.badge = visible("attack-badge") ? $("attack-badge").textContent : "";
    out.hudPvp = $("k-pvp").textContent;
    click($("btn-attack"));
    await until(() => q('[data-bact="reports"]'), "attack sheet");
    click(q('[data-bact="reports"]'));
    await until(() => q(".reps li"), "reports");
    out.reports = qa(".rep-main").map((x) => x.textContent.replace(/\s+/g, " ").trim());
    out.defenseRows = qa(".rep.defense").length;
    await until(() => !visible("attack-badge"), "badge cleared");
    out.badgeAfter = visible("attack-badge");
    click(q('[data-bact="replay"]'));
    await until(() => w.ZKBattle.mode === "play" && visible("battle"), "replay");
    out.replayName = $("b-name").textContent;
    out.replaySub = $("b-sub").textContent;
    click($("b-skip"));
    await until(() => q(".result"), "replay result", 15000);
    out.replayResult = q(".result h2").textContent;
    out.replayPct = $("b-pct").textContent;
    click(q('[data-bact="home"]'));
    await until(() => visible("game"), "home");
    click($("btn-log"));
    await until(() => d.querySelector("#sheet-body .log li"), "log");
    out.log = [...d.querySelectorAll("#sheet-body .log li span")].map((x) => x.textContent);
  }

  if (SCENARIO === "walksheet") {
    // مراجعة بالعين: كل جندي بست لحظات من دورة الخطوة (نفس كود الرسم الحقيقي) + لحظة ضربة + طايح
    await sleep(900);
    for (let i = 0; i < 4; i++) $("village").dispatchEvent(new w.WheelEvent("wheel", { deltaY: -100, clientX: W / 2, clientY: H / 2, bubbles: true, cancelable: true }));
    await sleep(300);
    V().pause(true);
    await sleep(100);
    const c = $("village").getContext("2d");
    c.setTransform(2, 0, 0, 2, 0, 0);
    c.fillStyle = "#c9a55e"; c.fillRect(0, 0, W, H);
    const big = process.env.ZK_WALK_BIG ? process.env.ZK_WALK_BIG.split(",") : null;   // تكبير لأنواع معينة
    const kinds = big || ["warrior", "archer", "giant", "wizard", "healer", "knight"];
    const cols = big ? [0, 0.25, 0.5, 0.75] : [0, 0.125, 0.25, 0.375, 0.5, 0.625, "hit", "fall"];
    const cw = W / cols.length, rh = H / kinds.length;
    kinds.forEach((k, r) => cols.forEach((ph, i) => {
      const o = ph === "hit" ? { lunge: 6, lean: 0.22 } : ph === "fall" ? { fall: 0.7 } : { move: 1, phase: ph };
      if (big) o.scale = 2.2;
      V().figure(c, k, cw * i + cw / 2, rh * (r + 1) - 8, o);
    }));
    if (save) save(SNAP);
    out.saved = SNAP;
  }

  if (SCENARIO === "snapshot") {
    await sleep(900);                                // الصور تنحمّل والمؤثرات تتحرك
    const mine = byKind("gold_mine")[0];
    const focus = process.env.ZK_FOCUS ? process.env.ZK_FOCUS.split(",").map(Number) : null;
    if (focus) V().centerOn(focus[0], focus[1], focus[2] || 1); else if (mine) V().centerOn(mine.x + 4, mine.y - 1, 1);
    for (let i = 0; i < Number(process.env.ZK_ZOOM || 0); i++) {      // تكبير (عجلة الماوس على وسط الشاشة)
      $("village").dispatchEvent(new w.WheelEvent("wheel", { deltaY: -100, clientX: W / 2, clientY: H / 2, bubbles: true, cancelable: true }));
    }
    await sleep(400);
    const castle = byKind("castle")[0];
    if (castle && process.env.ZK_SELECT) { await tapAt(V().screenOf(castle.id)); await sleep(300); }
    if (save) save(SNAP);
    out.saved = SNAP;
  }
  out.errors = errors;
  process.stdout.write(JSON.stringify(out));
  setTimeout(() => process.exit(0), 10);
}

main().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e), errors: ERRORS })); process.exit(1); });
