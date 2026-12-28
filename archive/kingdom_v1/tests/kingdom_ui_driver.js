// مشغّل واجهة ZEENA KINGDOM الحقيقية (index.html + city.js + app.js) داخل jsdom ضد سيرفر اختبار حقيقي.
// يستخدمه tests/test_kingdom_buildings.py — يضغط المباني فعلياً ويرجع النتائج JSON.
// env: ZK_URL (…/zk/) • ZK_INIT (initData موقّعة) • JSDOM_DIR (مكان jsdom) • ZK_SCENARIO (main | after | cancel | hungry | army | battle | map | shop)
"use strict";
const path = require("path");
const fs = require("fs");
const { JSDOM } = require(path.join(process.env.JSDOM_DIR, "jsdom"));

const BASE = process.env.ZK_URL, INIT = process.env.ZK_INIT, SCENARIO = process.env.ZK_SCENARIO || "main";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(fn, what, ms = 4000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = fn();
    if (v) return v;
    if (Date.now() > end) throw new Error("timeout: " + what);
    await sleep(15);
  }
}

async function main() {
  let html = await (await fetch(BASE)).text();
  html = html.replace(/<script[\s\S]*?<\/script>/g, "");             // نشغّل app.js بأنفسنا (بدون telegram.org)
  const dom = new JSDOM(html, { url: BASE, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  w.fetch = (u, o) => fetch(new URL(u, BASE), o);
  w.Telegram = { WebApp: { initData: INIT, ready() {}, expand() {}, setHeaderColor() {}, setBackgroundColor() {},
    HapticFeedback: { impactOccurred() {} } } };
  // jsdom ما فيه canvas: سياق وهمي يسجّل اللي ينكتب (fillText) عشان نتأكد إن القلاع والأعلام انرسمت فعلاً
  const drawn = [];
  const ctx2d = new Proxy({}, { get(target, key) {
    if (key in target) return target[key];
    if (key === "fillText") return (t) => drawn.push(String(t));
    if (key === "createImageData") return (cw, ch) => ({ data: new Uint8ClampedArray(cw * ch * 4) });
    if (key === "measureText") return () => ({ width: 10 });
    return () => {};
  }, set(target, key, value) { target[key] = value; return true; } });
  w.HTMLCanvasElement.prototype.getContext = () => ctx2d;
  w.HTMLCanvasElement.prototype.setPointerCapture = () => {};
  w.HTMLCanvasElement.prototype.getBoundingClientRect = () => ({ width: 360, height: 480, top: 0, left: 0, right: 360, bottom: 480 });
  w.ResizeObserver = class { observe() {} };
  const errors = [];
  w.addEventListener("error", (e) => errors.push(String(e.message)));
  w.addEventListener("unhandledrejection", (e) => errors.push(String(e.reason)));
  w.eval(fs.readFileSync(path.join(__dirname, "..", "zina", "kingdom", "static", "city.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(__dirname, "..", "zina", "kingdom", "static", "app.js"), "utf8"));

  const $ = (id) => d.getElementById(id);
  const visible = (id) => $(id) && !$(id).classList.contains("hidden");
  const click = (el) => el.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  const card = (kind) => d.querySelector(`#buildings .bld[data-kind="${kind}"]`);
  const sheetName = () => (d.querySelector("#sheet-body h2") || {}).textContent;
  const out = { scenario: SCENARIO, errors };

  await until(() => visible("game"), "game screen");
  if (visible("tip")) click($("tip-ok"));
  out.cards = [...d.querySelectorAll("#buildings .bld[data-kind]")].map((el) => ({
    kind: el.dataset.kind, tag: el.querySelector(".lvl").textContent, tappable: el.classList.contains("tap"),
    busy: (el.querySelector(".b-q") || {}).textContent || null }));
  out.resources = [...d.querySelectorAll("#resources .r-v")].map((el) => el.textContent);

  // كل مبنى: ضغطة ← نافذة تفاصيله هو (اسمه، المستوى، الوظيفة، الإنتاج، التكلفة، الزر)
  out.sheets = {};
  for (const { kind } of out.cards) {
    const name = card(kind).querySelector("b").textContent;
    $("sheet").classList.add("hidden"); $("sheet-body").innerHTML = "";
    click(card(kind).querySelector(".muted"));                       // ضغطة على نص داخل البطاقة (مو البطاقة نفسها)
    await until(() => visible("sheet") && sheetName() === name, "sheet for " + kind);
    const body = $("sheet-body");
    out.sheets[kind] = {
      name: sheetName(), text: body.textContent, costRows: body.querySelectorAll(".cost .c-row").length,
      up: $("b-up") ? $("b-up").textContent : null, why: $("b-why") ? $("b-why").textContent : null,
      disabled: !!body.querySelector("button.btn[disabled]"),
    };
    click($("sheet-close"));
    if (visible("sheet")) throw new Error("sheet did not close for " + kind);
  }

  if (SCENARIO === "main") {
    // 1) تطوير القلعة: زر التطوير ← تأكيد فيه التكلفة ← تأكيد الترقية
    click(card("castle"));
    await until(() => $("b-up"), "castle upgrade button");
    click($("b-up"));
    await until(() => $("b-confirm"), "confirm step");
    out.confirmText = d.querySelector("#sheet-body .confirm").textContent;
    click($("b-cancel"));                                             // «رجوع» ما يخصم شي
    await until(() => $("b-up"), "back from confirm");
    out.afterCancel = [...d.querySelectorAll("#resources .r-v")].map((el) => el.textContent);
    click($("b-up")); await until(() => $("b-confirm"), "confirm again");
    click($("b-confirm"));
    await until(() => !$("toast").classList.contains("hidden") && $("toast").textContent.includes("بدأ"), "upgrade toast");
    out.toast = $("toast").textContent;
    out.sheetAfter = $("sheet-body").textContent;
    out.resourcesAfter = [...d.querySelectorAll("#resources .r-v")].map((el) => el.textContent);
    out.castleCard = card("castle").textContent;
    click($("sheet-close"));
  }
  if (SCENARIO === "after") {
    // رفض من السيرفر وقت التأكيد: نافذة المنجم جاهزة، بس جهاز ثاني شغّل العمّال قبل ما يضغط «تأكيد الترقية»
    click(card("mine"));
    await until(() => $("b-up"), "mine upgrade button");
    click($("b-up")); await until(() => $("b-confirm"), "mine confirm");
    const other = await fetch(new URL("api/upgrade", BASE), { method: "POST",
      headers: { "Content-Type": "application/json", "X-Init-Data": INIT }, body: JSON.stringify({ rid: "other-device-0001", kind: "sawmill" }) });
    out.otherDevice = (await other.json()).ok;
    $("toast").classList.add("hidden");
    click($("b-confirm"));
    await until(() => !$("toast").classList.contains("hidden") && $("toast").textContent.startsWith("❌"), "refusal toast");
    out.refusal = $("toast").textContent;
    await until(() => $("b-why"), "sheet shows the reason");
    out.refusalSheet = { why: $("b-why").textContent, confirm: !!$("b-confirm") };
    out.resourcesAfterRefusal = [...d.querySelectorAll("#resources .r-v")].map((el) => el.textContent);
  }
  // المرحلة 2.2: بطاقة الغذاء (الإنتاج/الأكل/الجوع) — من السيرفر
  out.foodCard = $("food").textContent;
  out.foodHungry = $("food").classList.contains("hungry");
  out.rates = Object.fromEntries([...d.querySelectorAll("#resources .res[data-res]")].map((el) => [el.dataset.res, el.querySelector(".r-r").textContent]));
  out.unitsText = $("units").textContent;
  const resNow = () => [...d.querySelectorAll("#resources .r-v")].map((el) => el.textContent);
  if (SCENARIO === "cancel") {
    // تطوير القلعة ← «إلغاء» ← تأكيد فيه المرتجع (50%) ← «رجوع» ما يسوي شي ← تأكيد الإلغاء
    click(card("castle")); await until(() => $("b-up"), "castle upgrade button");
    click($("b-up")); await until(() => $("b-confirm"), "confirm step");
    click($("b-confirm"));
    await until(() => $("b-stop"), "cancel button while building");
    out.stopText = $("b-stop").textContent;
    out.resourcesBuilding = resNow();
    click($("b-stop")); await until(() => $("c-confirm"), "cancel confirm");
    out.refundText = d.querySelector("#sheet-body .refund").textContent;
    click($("c-back")); await until(() => $("b-stop"), "back from cancel");
    out.afterBack = resNow();
    click($("b-stop")); await until(() => $("c-confirm"), "cancel confirm again");
    $("toast").classList.add("hidden");
    click($("c-confirm"));
    await until(() => !$("toast").classList.contains("hidden") && $("toast").textContent.includes("انلغى"), "cancel toast");
    out.cancelToast = $("toast").textContent;
    out.resourcesCancelled = resNow();
    out.castleCardAfter = card("castle").textContent;
    out.sheetAfterCancel = { up: $("b-up") ? $("b-up").textContent : null, stop: !!$("b-stop"),
      why: $("b-why") ? $("b-why").textContent : null };
  }
  const toastHas = (txt) => !$("toast").classList.contains("hidden") && $("toast").textContent.includes(txt);
  const unitCard = (kind) => d.querySelector(`#units .unit[data-unit="${kind}"]`);
  if (SCENARIO === "army") {
    // المرحلة 3: كل الوحدات الست ظاهرة وتنضغط؛ المقفولة تقول ليش؛ تدريب بتأكيد ← الطابور ← إلغاء بمرتجع
    out.armySub = $("army-sub").textContent;
    out.unitCards = [...d.querySelectorAll("#units .unit[data-unit]")].map((el) => el.dataset.unit);
    click(unitCard("siege")); await until(() => visible("sheet") && $("u-why"), "locked unit reason");
    out.siegeWhy = $("u-why").textContent; out.siegeText = $("sheet-body").textContent;
    click($("sheet-close"));
    click(unitCard("infantry").querySelector("span")); await until(() => $("u-train"), "train button");
    out.infantryText = $("sheet-body").textContent;
    $("u-count").value = "5"; $("u-count").dispatchEvent(new w.Event("change"));
    await until(() => $("u-train") && $("u-train").textContent.includes("5"), "count 5");
    out.trainButton = $("u-train").textContent;
    out.costFor5 = $("sheet-body").querySelector(".cost").textContent;
    click($("u-train")); await until(() => $("u-confirm"), "train confirm");
    out.trainConfirm = d.querySelector("#sheet-body .confirm").textContent;
    click($("u-back")); await until(() => $("u-train"), "back from train confirm");
    out.afterTrainBack = resNow();
    click($("u-train")); await until(() => $("u-confirm"), "train confirm again");
    $("toast").classList.add("hidden");
    click($("u-confirm")); await until(() => toastHas("بدأ تدريب"), "train toast");
    out.trainToast = $("toast").textContent; out.resourcesTrained = resNow();
    click($("sheet-close"));
    await until(() => d.querySelector("#training .t-row"), "training row");
    out.trainingRow = d.querySelector("#training .t-row").textContent;
    click(d.querySelector("#training [data-cancel-train]")); await until(() => $("ct-confirm"), "cancel training confirm");
    out.cancelTrainText = $("sheet-body").textContent;
    $("toast").classList.add("hidden");
    click($("ct-confirm")); await until(() => toastHas("انلغى التدريب"), "cancel training toast");
    out.cancelTrainToast = $("toast").textContent; out.resourcesAfterCancelTrain = resNow();
    out.trainingAfter = $("training").textContent;
  }
  if (SCENARIO === "battle") {
    // مملكة ثانية هاجمتنا ← التقرير بسجل المعارك ← «رد الهجوم» ← نافذتها ← «⚔️ هجوم» ← اختيار الجنود ← التقرير
    await until(() => d.querySelector("#reports .rep"), "reports list");
    out.reportsText = $("reports").textContent;
    click(d.querySelector("#reports .rep")); await until(() => $("r-enemy"), "report sheet");
    out.defenseReport = $("sheet-body").textContent;
    click($("r-enemy")); await until(() => $("i-attack") || $("i-why"), "enemy info");
    out.enemyInfo = $("sheet-body").textContent;
    click($("i-attack")); await until(() => $("a-go"), "attack sheet");
    out.attackSheet = $("sheet-body").textContent;
    out.goDisabledAtZero = $("a-go").disabled;
    out.defenderPickable = !!d.querySelector('#sheet-body [data-pick="defender"]');
    click(d.querySelector('#sheet-body [data-all="infantry"]')); await until(() => $("a-go") && !$("a-go").disabled, "picked infantry");
    $("toast").classList.add("hidden");
    click($("a-go")); await until(() => d.querySelector("#sheet-body .result"), "battle result");
    out.attackReport = $("sheet-body").textContent;
    await until(() => toastHas("المعركة"), "battle toast");
    out.battleToast = $("toast").textContent;
    await until(() => d.querySelectorAll("#reports .rep").length >= 2, "two reports");
    out.reportsAfter = [...d.querySelectorAll("#reports .rep")].map((el) => el.textContent);
    out.unitsAfter = $("units").textContent;
    // توقيت الهجوم: بعد الهجوم «الهجوم الجاي بعد…» والدفاع شغال؛ وزر الهجوم على نفس المملكة يقول متى
    out.atkStatus = $("atk-status").textContent;
    out.bars = [...d.querySelectorAll("#sheet-body .bar span")].map((el) => el.textContent);
    click($("r-enemy")); await until(() => $("i-why"), "cooldown reason in info");
    out.cooldownWhy = $("i-why").textContent;
  }
  if (SCENARIO === "map") {
    // الخريطة تبدأ داخل مدينتي: المباني على الأرض والناس يمشون؛ الضغط على مبنى يفتح نافذته.
    // تصغير ← العالم: قلعة لكل مملكة (شكلها حسب المستوى) + علم بالشعار + الاسم؛ الضغط على قلعة غيري يفتح معلوماتها،
    // والضغط على قلعتي من بعيد يدخلني مدينتي.
    const me = await (await fetch(new URL("api/me", BASE), { method: "POST", headers: { "X-Init-Data": INIT, "Content-Type": "application/json" }, body: "{}" })).json();
    const map = () => $("world-map"), wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const press = (px, py) => {
      for (const type of ["pointerdown", "pointerup"]) {
        const ev = new w.Event(type, { bubbles: true });
        Object.defineProperties(ev, { offsetX: { value: px }, offsetY: { value: py }, pointerId: { value: 1 } });
        map().dispatchEvent(ev);
      }
    };
    const tap = (tx, ty) => { const cam = map().cam; press(180 + (tx + 0.5 - cam.x) * cam.s, 240 + (ty + 0.5 - cam.y) * cam.s); };
    const box = (kind) => map().hits.find((h) => h.kind === kind);
    click(d.querySelector('.tab[data-view="map"]'));
    if (visible("tip")) click($("tip-ok"));
    await until(() => map().city && map().city.people > 0, "city drawn");
    out.startZoom = map().cam.s; out.city = map().city; out.cityDrawn = drawn.slice();
    const frames0 = drawn.length; await wait(400); out.animated = drawn.length > frames0;    // الناس يتحركون (إطارات جديدة)
    out.cityTaps = {};
    for (const kind of ["farm", "mine", "barracks", "workshop"]) {
      const b = box(kind); press((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2);
      await until(() => visible("sheet") && $("sheet-body").textContent.length > 20, `${kind} sheet`);
      out.cityTaps[kind] = $("sheet-body").textContent; click($("sheet-close")); await wait(30);
    }
    const g = map().city.half;                            // أرض فاضية بمدينتي (مو مبنى) ← معلومات مملكتي
    press(180 - 0.88 * g, 240 + 0.05 * g); await until(() => visible("sheet") && $("i-castle"), "my kingdom info");
    out.myInfo = $("sheet-body").textContent; click($("sheet-close"));
    click($("map-home"));                                 // طلوع من المدينة للعالم
    await until(() => map().cam.s < 20 && map().castles.length >= 2, "castles drawn"); await wait(600);
    out.castles = map().castles; out.outHits = map().hits.length;
    out.drawn = drawn.slice();
    click($("map-legend-btn")); out.legend = $("map-legend").textContent;
    const other = out.castles.find((c) => c.id !== me.kingdom.id);
    tap(other.x, other.y); await until(() => visible("sheet") && $("i-castle"), "other kingdom info");
    out.otherInfo = $("sheet-body").textContent; out.otherCastleSvg = !!d.querySelector("#i-castle svg");
    out.otherAttack = $("i-attack") ? "attack" : ($("i-why") ? $("i-why").textContent : null);
    click($("sheet-close"));
    tap(me.kingdom.x, me.kingdom.y);                       // قلعتي من بعيد ← يدخل مدينتي
    await until(() => map().cam.s > 100, "fly into my city"); out.flewIn = map().cam.s;
    click($("map-home")); await until(() => map().cam.s < 20, "out again"); await wait(600);
    drawn.length = 0;
    for (let i = 0; i < 7; i++) click(d.querySelector('#view-map .tool[data-zoom="-1"]'));   // بعيد ← نقاط بدل القلاع
    drawn.length = 0; click(d.querySelector('#view-map .tool[data-zoom="-1"]'));
    out.drawnFar = drawn.slice();
    click($("map-home")); await until(() => map().cam.s > 100, "back into my city"); await wait(300);
    const frames2 = drawn.length; await wait(300); out.animatedAgain = drawn.length > frames2;
    click(d.querySelector('.tab[data-view="kingdom"]')); await wait(200);   // طلعت من الخريطة (وأنا بالمدينة) ← الحركة توقف
    const frames1 = drawn.length; await wait(300); out.stoppedOffMap = drawn.length === frames1;
  }
  if (SCENARIO === "shop") {
    // متجر زينا: الأقسام والأغراض وسبب المنع ظاهر، شراء بتأكيد، والتعزيز يبين والحد ينقص
    const items = () => Object.fromEntries([...d.querySelectorAll(".shop-item")].map((el) => [el.dataset.item, el.textContent]));
    click(d.querySelector('.tab[data-view="shop"]'));
    if (visible("tip")) click($("tip-ok"));
    await until(() => d.querySelectorAll(".shop-item").length > 0, "shop items");
    out.groups = [...d.querySelectorAll("#shop h3")].map((el) => el.textContent);
    out.items = items();
    click(d.querySelector('.shop-item[data-item="shields"]'));
    await until(() => visible("sheet") && $("shop-buy"), "shop sheet");
    out.sheet = $("sheet-body").textContent;
    click($("shop-buy"));
    await until(() => visible("toast") && $("toast").textContent.includes("✅"), "bought toast");
    out.toast = $("toast").textContent;
    out.boosts = $("shop-boosts").textContent;
    out.items_after = items();
    out.wallet_after = Object.fromEntries([...d.querySelectorAll("#shop-wallet span")].map((el) => [el.dataset.res, el.textContent.replace(/[^0-9]/g, "")]));
  }
  out.ok = errors.length === 0;
  process.stdout.write(JSON.stringify(out));
  w.close();
}

main().catch((e) => { process.stdout.write(JSON.stringify({ ok: false, fatal: String(e && e.stack || e) })); process.exit(1); });
