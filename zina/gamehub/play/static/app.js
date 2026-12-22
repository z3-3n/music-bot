/* ZEENA PLAY — واجهة الـMini App. المتصفح يرسل «نيّة الحركة» بس، والسيرفر يتحقق ويرد بالحالة.
   الأسماء تنكتب بـ textContent دايماً (ما فيه innerHTML لأي نص جاي من برا). */
(function () {
  "use strict";
  var W = window.Telegram && window.Telegram.WebApp;
  var $ = function (id) { return document.getElementById(id); };
  var SVG = "http://www.w3.org/2000/svg";
  var ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

  var ERR = {
    busy: "عندك غرفة شغالة — كمّلها أو ألغها أول", no_room: "ما لقينا غرفة بهالكود",
    full: "الغرفة مليانة — المباراة بدأت", finished: "هالغرفة خلصت", rate: "شوي شوي 🙂 جرّب بعد دقيقة",
    not_your_turn: "مو دورك", stale: "الحركة وصلت متأخرة", col_full: "العمود مليان",
    taken: "الخط مرسوم من قبل", bad_col: "حركة غير صحيحة", bad_line: "حركة غير صحيحة",
    bad_move: "حركة غير صحيحة", not_playing: "المباراة مو شغالة", server_full: "السيرفر مزحوم الحين، جرّب بعد شوي",
    bad_game: "اللعبة مو متاحة", not_player: "ما أنت لاعب بهالغرفة", bad_request: "طلب غير صحيح",
    bad_cell: "حركة غير صحيحة", not_host: "صاحب الغرفة بس يقدر يبدأ", not_waiting: "اللعبة بدأت",
    need_players: "العدد ما كمل للحين", out: "طلعت من هالمباراة", cell_taken: "الخانة مو فاضية"
  };
  var SEAT_COLORS = ["var(--p0)", "var(--sq1)", "#3cc878", "#ffc93c", "#b06cff", "#ff8a3c", "#3ce0d0", "#ff6cc8"];

  var S = { sock: null, me: null, games: [], room: null, bot: "", stats: { played: 0, won: 0 },
            hint: "", tries: 0, stop: false, left: null, leftAt: 0, pending: false, dismissed: "", counted: "" };
  try { S.hint = (new URLSearchParams(location.search).get("r") || "").toUpperCase(); } catch (e) { S.hint = ""; }

  // ─── أدوات ───
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function svg(tag, attrs) {
    var e = document.createElementNS(SVG, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }
  function show(id) {
    ["loading", "home", "waiting", "game"].forEach(function (s) { $(s).classList.toggle("hidden", s !== id); });
  }
  function toast(text) {
    var t = $("toast");
    t.textContent = text;
    t.classList.remove("hidden");
    clearTimeout(toast.h);
    toast.h = setTimeout(function () { t.classList.add("hidden"); }, 2600);
  }
  function haptic(kind) {
    try {
      if (!W || !W.HapticFeedback) return;
      if (kind === "move") W.HapticFeedback.impactOccurred("light");
      else W.HapticFeedback.notificationOccurred(kind);
    } catch (e) { /* أجهزة بدون اهتزاز */ }
  }
  function confirmThen(text, fn) {
    if (W && W.showConfirm) { try { W.showConfirm(text, function (ok) { if (ok) fn(); }); return; } catch (e) { /* نسخة قديمة */ } }
    if (window.confirm(text)) fn();
  }
  function send(obj) {
    if (S.sock && S.sock.readyState === 1) { S.sock.send(JSON.stringify(obj)); return true; }
    toast("🔌 الاتصال مقطوع، لحظة…");
    return false;
  }
  function inviteLink(code) { return S.bot ? "https://t.me/" + S.bot + "?start=zp_" + code : ""; }
  function gameOf(id) { for (var i = 0; i < S.games.length; i++) if (S.games[i].id === id) return S.games[i]; return null; }
  function isActive(room) { return room && (room.status === "waiting" || room.status === "playing"); }

  // ─── الاتصال ───
  function connect() {
    var data = W && W.initData ? W.initData : "";
    if (!data) { $("loading-text").textContent = "افتح الألعاب من زر «🎮 ألعاب أونلاين» في خاص زينا."; return; }
    var sock = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/zp/play/ws");
    S.sock = sock;
    sock.onopen = function () { sock.send(JSON.stringify({ t: "hello", initData: data })); };
    sock.onmessage = function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      onMessage(m);
    };
    sock.onclose = function (ev) {
      if (S.sock !== sock) return;
      S.sock = null;
      S.pending = false;
      if (ev.code === 4002) {
        S.stop = true;
        $("net").textContent = "📱 فتحت اللعبة من مكان ثاني — هذي النافذة توقفت.";
        $("net").classList.remove("hidden");
        return;
      }
      if (ev.code === 4001 || S.stop) { S.stop = true; return; }
      $("net").classList.remove("hidden");
      setTimeout(connect, Math.min(10000, 1000 * Math.pow(2, S.tries++)));
    };
  }

  function onMessage(m) {
    if (m.t === "welcome") {
      S.tries = 0;
      $("net").classList.add("hidden");
      S.me = m.me; S.games = m.games || []; S.bot = m.bot || ""; S.stats = m.stats || S.stats;
      if (m.room && m.room.status === "finished") S.counted = m.room.code;   // محسوبة بإحصائيات السيرفر
      renderHome();
      var hint = S.hint || m.start || "";
      S.hint = "";
      if (hint && !isActive(m.room) && hint.length === 6) { setRoom(null); send({ t: "join", code: hint }); }
      else setRoom(m.room);
    } else if (m.t === "room") {
      S.pending = false;
      setRoom(m.room);
    } else if (m.t === "error") {
      S.pending = false;
      if (m.reason === "auth" || m.reason === "auth_expired") {
        S.stop = true;
        show("loading");
        $("loading-text").textContent = "⚠️ ما قدرنا نتحقق من حسابك — سكّر الصفحة وافتحها من جديد من زر زينا.";
        return;
      }
      var reason = m.reason === "taken" && S.room && S.room.game === "xo" ? "cell_taken" : m.reason;
      toast(ERR[reason] || "صار خطأ، جرّب مرة ثانية");
      if (S.room) setRoom(S.room);
    }
  }

  // ─── الشاشات ───
  function renderHome() {
    var me = S.me || { name: "" };
    $("me-name").textContent = me.name;
    $("me-avatar").textContent = (me.name || "؟").trim().charAt(0) || "؟";
    var st = S.stats || { played: 0, won: 0 };
    $("me-stats").textContent = "🎯 " + st.played + " مباراة · 🏆 " + st.won + " فوز";
    var grid = $("games");
    grid.textContent = "";
    S.games.forEach(function (g) {
      var card = el("div", "game-card" + (g.status === "available" ? "" : " soon"));
      card.setAttribute("role", "button");
      card.setAttribute("tabindex", "0");
      card.appendChild(el("div", "ge", g.emoji));
      card.appendChild(el("div", "gt", g.title));
      card.appendChild(el("div", "gb", g.blurb || ""));
      if (g.rules) card.appendChild(el("div", "gp", "👥 " + g.rules.players));
      card.appendChild(el("span", "badge", g.status === "available" ? "متاحة ✅" : "قريباً"));
      if (g.status === "available") {
        var help = el("button", "help", "❔");
        help.setAttribute("aria-label", "شرح اللعبة");
        help.addEventListener("click", function (ev) { ev.stopPropagation(); showRules(g.id); });
        card.appendChild(help);
        card.addEventListener("click", function () {
          if (isActive(S.room)) { setRoom(S.room); return; }
          send({ t: "create", game: g.id });
        });
      }
      grid.appendChild(card);
    });
  }

  // ─── ❔ شرح اللعبة ───
  function showRules(gameId) {
    var g = gameOf(gameId);
    if (!g || !g.rules) return;
    var r = g.rules, body = $("rules-body");
    $("rules-emoji").textContent = g.emoji;
    $("rules-title").textContent = "شرح " + g.title;
    body.textContent = "";
    function section(title, text, cls) {
      if (!text) return;
      body.appendChild(el("h3", null, title));
      body.appendChild(el("p", cls || null, text));
    }
    section("🎯 الهدف", r.goal);
    section("👥 عدد اللاعبين", r.players);
    if (r.how && r.how.length) {
      body.appendChild(el("h3", null, "🕹 طريقة اللعب"));
      var ol = el("ol");
      r.how.forEach(function (step) { ol.appendChild(el("li", null, step)); });
      body.appendChild(ol);
    }
    section("🏆 كيف تفوز", r.win);
    section("🤝 التعادل", r.draw);
    section("⏱ مدة الجولة", r.round);
    section("💡 مثال", r.example, "ex");
    $("rules").classList.remove("hidden");
  }
  function hideRules() { $("rules").classList.add("hidden"); }

  function goHome() {
    $("result").classList.add("hidden");
    renderHome();
    show("home");
  }

  function setRoom(room) {
    S.room = room;
    if (!room) { goHome(); return; }
    S.left = room.left; S.leftAt = Date.now();
    if (room.status === "waiting") { renderWaiting(room); $("result").classList.add("hidden"); show("waiting"); }
    else if (room.status === "playing") { renderGame(room); $("result").classList.add("hidden"); show("game"); }
    else if (room.status === "finished") { renderGame(room); show("game"); showResult(room); }
    else {
      if (room.seat === 0 && room.result && room.result.reason === "expired") toast("⌛ الغرفة انتهت بدون خصم");
      S.room = null;
      goHome();
    }
  }

  function renderWaiting(room) {
    $("wait-emoji").textContent = room.emoji;
    $("wait-title").textContent = room.title;
    $("wait-code").textContent = room.code;
    var group = (room.max || 2) > 2;                  // لعبة جماعية ← غرفة انتظار فيها الأسماء وزر «ابدأ»
    $("lobby").classList.toggle("hidden", !group);
    $("wait-text").textContent = group ? "ننتظر باقي اللاعبين…" : "ننتظر خصمك يدخل…";
    $("cancel-btn").textContent = room.seat === 0 ? "❌ إلغاء الغرفة" : "🚪 اطلع من الغرفة";
    if (!group) return;
    $("lobby-count").textContent = "👥 " + room.players.length + " من " + room.max + " (أقل شي " + room.min + ")";
    var list = $("lobby-players");
    list.textContent = "";
    room.players.forEach(function (p, i) {
      var row = el("div", "lobby-player");
      var dot = el("span", "dot");
      dot.style.background = colorVar(room, i);
      row.appendChild(dot);
      row.appendChild(el("span", null, p.name + (i === 0 ? " 👑" : "") + (i === room.seat ? " (أنت)" : "")));
      list.appendChild(row);
    });
    var canStart = room.seat === 0 && room.players.length >= room.min;
    $("start-btn").classList.toggle("hidden", !canStart);
  }

  function colorVar(room, seat) {
    if ((room.max || 2) <= 2) {
      if (room.game === "squares") return seat ? "var(--sq1)" : "var(--sq0)";
      if (room.game === "xo") return seat ? "var(--sq1)" : "var(--p0)";
      return seat ? "var(--p1)" : "var(--p0)";
    }
    return SEAT_COLORS[seat % SEAT_COLORS.length];
  }

  function renderGame(room) {
    var playing = room.status === "playing";
    var bar = $("players");
    bar.textContent = "";
    room.players.forEach(function (p, i) {
      if (i === 1 && room.players.length === 2) bar.appendChild(el("div", "vs", "VS"));
      var box = el("div", "player");
      box.id = "p" + i;
      box.classList.toggle("active", playing && room.turn === i && !p.out);
      var dot = el("span", "dot");
      dot.style.background = colorVar(room, i);
      box.appendChild(dot);
      var mark = room.game === "xo" && room.state && room.state.x != null ? (room.state.x === i ? "❌ " : "⭕ ") : "";
      box.appendChild(el("span", "pname", mark + p.name + (i === room.seat ? " (أنت)" : "")));
      var state = "";
      if (room.game === "squares" && room.state) state = "▪️ " + room.state.score[i] + " مربع";
      if (p.out) state = "🚪 طلع";
      else if (playing && p.away != null) state = "🔌 يرجع خلال " + p.away + "ث";
      else if (playing && !p.online && !state) state = "غير متصل";
      box.appendChild(el("span", "pstate muted small", state));
      bar.appendChild(box);
    });
    $("game-code").textContent = "#" + room.code;
    $("resign-btn").classList.toggle("hidden", !playing);
    updateTurn();
    var mine = playing && room.seat === room.turn && !S.pending;
    if (room.game === "connect4") renderConnect4(room, mine);
    else if (room.game === "squares") renderSquares(room, mine);
    else if (room.game === "xo") renderXO(room, mine);
    else $("board").textContent = "";
  }

  function renderXO(room, mine) {
    var b = $("board");
    b.textContent = "";
    var st = room.state, grid = el("div", "xo" + (mine ? "" : " locked")), win = {};
    ((room.result && room.result.line) || []).forEach(function (rc) { win[rc[0] + "," + rc[1]] = 1; });
    for (var r = 0; r < 3; r++) {
      for (var c = 0; c < 3; c++) {
        var v = st.board[r][c], cell = el("button", "xo-cell");
        if (v) {
          cell.classList.add("s" + (v - 1));
          cell.textContent = (v - 1) === st.x ? "✕" : "◯";
        }
        if (st.last && st.last[0] === r && st.last[1] === c) cell.classList.add("last");
        if (win[r + "," + c]) cell.classList.add("win");
        cell.setAttribute("data-r", r);
        cell.setAttribute("data-c", c);
        cell.setAttribute("aria-label", "خانة " + (r * 3 + c + 1));
        grid.appendChild(cell);
      }
    }
    if (mine) {
      grid.addEventListener("click", function (ev) {
        var t = ev.target, r = t.getAttribute && t.getAttribute("data-r");
        if (r == null || S.pending) return;
        var c = t.getAttribute("data-c");
        if (st.board[+r][+c]) { toast(ERR.cell_taken); return; }
        if (send({ t: "move", code: room.code, move: { r: +r, c: +c }, n: st.moves })) {
          S.pending = true; grid.classList.add("locked"); haptic("move");
        }
      });
    }
    b.appendChild(grid);
  }

  function updateTurn() {
    var room = S.room, t = $("turn");
    if (!room || room.status !== "playing") { t.textContent = ""; t.classList.remove("mine"); return; }
    var left = S.left == null ? null : Math.max(0, S.left - Math.floor((Date.now() - S.leftAt) / 1000));
    var clock = left == null ? "" : " ⏱ " + left;
    var me = room.seat != null ? room.players[room.seat] : null;
    if (me && me.out) { t.textContent = "🚪 طلعت من المباراة — تقدر تتابع"; t.classList.remove("mine"); return; }
    var mine = room.seat === room.turn;
    var other = room.players[room.turn] ? room.players[room.turn].name : "";
    t.textContent = mine ? "🎯 دورك!" + clock : "⏳ دور " + other + clock;
    t.classList.toggle("mine", mine);
  }

  function renderConnect4(room, mine) {
    var b = $("board");
    b.textContent = "";
    var grid = el("div", "c4" + (mine ? "" : " locked"));
    var st = room.state, win = {};
    ((room.result && room.result.line) || []).forEach(function (rc) { win[rc[0] + "," + rc[1]] = 1; });
    for (var r = 0; r < 6; r++) {
      for (var c = 0; c < 7; c++) {
        var v = st.board[r][c], cell = el("div", "c4-cell");
        if (v) cell.classList.add("s" + (v - 1));
        if (st.last && st.last[0] === r && st.last[1] === c) cell.classList.add("last");
        if (win[r + "," + c]) cell.classList.add("win");
        cell.setAttribute("data-c", c);
        grid.appendChild(cell);
      }
    }
    if (mine) {
      grid.addEventListener("click", function (ev) {
        var c = ev.target.getAttribute && ev.target.getAttribute("data-c");
        if (c == null || S.pending) return;
        if (st.board[0][+c]) { toast(ERR.col_full); return; }
        if (send({ t: "move", code: room.code, move: { col: +c }, n: st.moves })) {
          S.pending = true; grid.classList.add("locked"); haptic("move");
        }
      });
    }
    b.appendChild(grid);
  }

  function renderSquares(room, mine) {
    var b = $("board");
    b.textContent = "";
    var st = room.state, n = st.size, sp = 48, m = 18, dim = m * 2 + sp * n;
    var root = svg("svg", { viewBox: "0 0 " + dim + " " + dim, "class": "sq" + (mine ? "" : " locked") });
    var last = st.last ? st.last.join(",") : "";
    for (var r = 0; r < n; r++) for (var c = 0; c < n; c++) {
      var own = st.boxes[r][c];
      if (own) root.appendChild(svg("rect", { x: m + c * sp + 3, y: m + r * sp + 3, width: sp - 6, height: sp - 6, rx: 6, "class": "box s" + (own - 1) }));
    }
    function line(kind, r, c, x1, y1, x2, y2) {
      var v = st[kind][r][c], cls = "ln" + (v ? " s" + (v - 1) : "") + (last === kind + "," + r + "," + c ? " last" : "");
      root.appendChild(svg("line", { x1: x1, y1: y1, x2: x2, y2: y2, "class": cls }));
      if (!v && mine) root.appendChild(svg("line", { x1: x1, y1: y1, x2: x2, y2: y2, "class": "hit", "data-k": kind, "data-r": r, "data-c": c }));
    }
    for (r = 0; r <= n; r++) for (c = 0; c < n; c++) line("h", r, c, m + c * sp, m + r * sp, m + (c + 1) * sp, m + r * sp);
    for (r = 0; r < n; r++) for (c = 0; c <= n; c++) line("v", r, c, m + c * sp, m + r * sp, m + c * sp, m + (r + 1) * sp);
    for (r = 0; r <= n; r++) for (c = 0; c <= n; c++) root.appendChild(svg("circle", { cx: m + c * sp, cy: m + r * sp, r: 5, "class": "pt" }));
    if (mine) {
      root.addEventListener("click", function (ev) {
        var k = ev.target.getAttribute && ev.target.getAttribute("data-k");
        if (!k || S.pending) return;
        var mv = { k: k, r: +ev.target.getAttribute("data-r"), c: +ev.target.getAttribute("data-c") };
        if (send({ t: "move", code: room.code, move: mv, n: st.moves })) {
          S.pending = true; root.setAttribute("class", "sq locked"); haptic("move");
        }
      });
    }
    b.appendChild(root);
  }

  function showResult(room) {
    if (S.dismissed === room.code) return;
    var res = room.result || {}, me = S.me ? S.me.id : null, won = res.winner === me, draw = res.winner == null;
    if (S.counted !== room.code && room.seat != null) {           // الإحصائيات بالصفحة (السيرفر يحفظها بالسجل)
      S.counted = room.code;
      S.stats.played += 1;
      if (won) S.stats.won += 1;
      haptic(won ? "success" : draw ? "warning" : "error");
    }
    $("result-emoji").textContent = draw ? "🤝" : won ? "🏆" : "😔";
    $("result-title").textContent = draw ? "تعادل" : won ? "فزت!" : "خسرت";
    var sq = room.game === "squares";
    var why = {
      win: won ? (sq ? "مربعاتك أكثر" : room.game === "xo" ? "صفّيت 3 بخط 👏" : "صفّيت 4 بخط 👏")
               : (sq ? "مربعات خصمك أكثر" : room.game === "xo" ? "خصمك صفّ 3 بخط" : "خصمك صفّ 4 بخط"),
      draw: "اللوحة امتلت بدون فايز",
      resign: won ? (room.players.length > 2 ? "الباقين انسحبوا" : "خصمك انسحب") : "انسحبت من المباراة",
      timeout: won ? "خلص وقت دور خصمك" : "خلص وقتك قبل ما تلعب",
      abandon: won ? "خصمك ما رجع خلال المهلة" : "ما رجعت للمباراة خلال المهلة"
    };
    $("result-reason").textContent = why[res.reason] || "";
    var score = "";
    if (sq && room.state && room.seat != null) score = room.state.score[room.seat] + " — " + room.state.score[1 - room.seat];
    $("result-score").textContent = score;
    $("result").classList.remove("hidden");
  }

  // ─── الأزرار ───
  $("code-btn").addEventListener("click", function () {
    var code = $("code-input").value.toUpperCase().split("").filter(function (ch) { return ALPHABET.indexOf(ch) !== -1; }).join("");
    if (code.length !== 6) { toast("الكود 6 حروف وأرقام"); return; }
    send({ t: "join", code: code });
  });
  $("share-btn").addEventListener("click", function () {
    var room = S.room;
    if (!room) return;
    var link = inviteLink(room.code), g = gameOf(room.game);
    if (!link) { toast("أرسل الكود لصديقك: " + room.code); return; }
    var text = "تعال نلعب " + (g ? g.title : "") + " بـ ZEENA PLAY 🎮 — كود الغرفة " + room.code;
    var share = "https://t.me/share/url?url=" + encodeURIComponent(link) + "&text=" + encodeURIComponent(text);
    if (W && W.openTelegramLink) W.openTelegramLink(share); else window.open(share, "_blank");
  });
  $("copy-btn").addEventListener("click", function () {
    var room = S.room;
    if (!room) return;
    var link = inviteLink(room.code) || room.code;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(link).then(function () { toast("✅ انسخ الرابط"); }, function () { toast(link); });
    } else toast(link);
  });
  $("cancel-btn").addEventListener("click", function () { send({ t: "leave" }); });
  $("start-btn").addEventListener("click", function () { if (S.room) send({ t: "start", code: S.room.code }); });
  $("wait-rules-btn").addEventListener("click", function () { if (S.room) showRules(S.room.game); });
  $("game-rules-btn").addEventListener("click", function () { if (S.room) showRules(S.room.game); });
  $("rules-close").addEventListener("click", hideRules);
  $("rules").addEventListener("click", function (ev) { if (ev.target === $("rules")) hideRules(); });
  $("resign-btn").addEventListener("click", function () {
    confirmThen("متأكد تبي تنسحب؟ تنحسب عليك خسارة.", function () { send({ t: "leave" }); });
  });
  $("again-btn").addEventListener("click", function () {
    var game = S.room && S.room.game;
    if (S.room) S.dismissed = S.room.code;
    S.room = null;
    $("result").classList.add("hidden");
    if (game) send({ t: "create", game: game });
  });
  $("home-btn").addEventListener("click", function () {
    if (S.room) S.dismissed = S.room.code;
    S.room = null;
    goHome();
  });

  setInterval(updateTurn, 1000);
  if (W) {
    try { W.ready(); W.expand(); if (W.disableVerticalSwipes) W.disableVerticalSwipes(); } catch (e) { /* نسخة قديمة */ }
  }
  connect();
})();
