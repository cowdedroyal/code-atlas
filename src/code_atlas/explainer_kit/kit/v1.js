/* atlas-explainer kit v1 — behaviour. No dependencies, no network.
 *
 * Host protocol (postMessage; the card runs in a sandboxed iframe):
 *   host → card  {type:"atlas:theme", theme:"light"|"dark", lang:"zh", scale:1.0}
 *   card → host  {type:"atlas:ready", kit:1}
 *                {type:"atlas:height", height:<px>}          whenever the content size changes
 *                {type:"atlas:open", target:"<path>#<symbol>"} when an atlas://… link is clicked
 *                {type:"atlas:close"}                         on Escape outside cinema mode
 */
(function () {
  "use strict";
  var KIT = 1;
  var root = document.documentElement;
  var inFrame = window.parent !== window;
  var legacy = false;             // an older stepper card: fixed px, light-only CSS
  var legacyRecalc = null;
  var normalScale = null;
  function post(msg) { if (inFrame) window.parent.postMessage(msg, "*"); }

  var I18N = {
    zh: { real: "真实数据", illustrative: "示意数据", undeclared: "未声明数据来源", from: "来自", at: "读取于",
          play: "播放", pause: "暂停", frame: "帧", next: "下一步", prev: "上一步", sceneHint: "点一下，看下一步",
          cinema: "放映", cinemaHint: "连播并朗读每一帧", exitCinema: "退出放映", replay: "重播",
          resume: "继续", reading: "朗读中", paused: "已暂停", ended: "放映结束", voice: "音色",
          prevEp: "上一集", nextEp: "下一集", epUnit: "集",
          readStep: "朗读", readSpeaking: "朗读中", readArmed: "跟读中",
          readStepHint: "朗读当前帧（手动切帧时自动跟读，不自动翻页）", readStopHint: "点击关闭朗读",
          layoutSide: "◫ 侧栏", layoutStack: "⬓ 底栏", layoutHint: "切换侧栏 / 底栏讲解布局",
          connecting: "正在连接语音…", retryVoice: "重试语音",
          ttsFallback: "语音不可用，按文字节奏播放", ttsBlocked: "浏览器没有可用的语音，按文字节奏播放",
          missing: "这张图没有随卡片打包（重新运行 atlas-explainer pack）" },
    en: { real: "Real data", illustrative: "Illustrative data", undeclared: "Source not declared", from: "from", at: "read",
          play: "Play", pause: "Pause", frame: "Frame", next: "Next step", prev: "Previous step", sceneHint: "Click to continue",
          cinema: "Play", cinemaHint: "Play every frame and read it aloud", exitCinema: "Exit", replay: "Replay",
          resume: "Resume", reading: "Reading", paused: "Paused", ended: "The end", voice: "Voice",
          prevEp: "Prev ep", nextEp: "Next ep", epUnit: "ep",
          readStep: "Read", readSpeaking: "Reading", readArmed: "Read on",
          readStepHint: "Read this frame aloud (reads on manual step change, no auto-advance)", readStopHint: "Click to stop reading aloud",
          layoutSide: "◫ Side", layoutStack: "⬓ Bottom", layoutHint: "Switch side / bottom layout",
          connecting: "Connecting voice…", retryVoice: "Retry voice",
          ttsFallback: "Speech is unavailable; using reading pace", ttsBlocked: "No voice is available; using reading pace",
          missing: "This picture was not packed into the card (re-run atlas-explainer pack)" }
  };
  function t(key) {
    var lang = (root.getAttribute("lang") || "en").toLowerCase().indexOf("zh") === 0 ? "zh" : "en";
    return I18N[lang][key];
  }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  /* ---- host messages ---------------------------------------------------- */
  var hostNav = null;
  window.addEventListener("message", function (e) {
    var d = e.data;
    if (!d) return;
    if (d.type === "atlas:nav") {
      hostNav = { index: Number(d.index) || 0, total: Number(d.total) || 0, prev: d.prev || null, next: d.next || null };
      updateCinemaNav();
      return;
    }
    if (d.type === "atlas:cinema") {
      if (d.on === false && cinema) exitCinema();
      else if (d.on === true && !cinema) { var cf = stepperFrames() || sceneFrames(); if (cf) enterCinema(cf, true); }
      return;
    }
    if (d.type === "atlas:go-step" && typeof d.step === "number") { var sf = sceneFrames(); if (sf) sf.go(d.step); return; }
    if (d.type !== "atlas:theme") return;
    // Compare the theme that is actually in effect: the first message normally repeats the OS theme, and a message
    // without a valid theme must not rebuild live views (or throw away the reader's zoom and pan).
    var theme = currentTheme();
    if (d.theme === "light" || d.theme === "dark") root.setAttribute("data-theme", d.theme);
    if (currentTheme() !== theme) refreshCharts();
    if (typeof d.lang === "string" && /^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i.test(d.lang)) {
      root.setAttribute("lang", d.lang);
      relabel();
    }
    if (typeof d.scale === "number" && d.scale >= 0.5 && d.scale <= 3) {
      normalScale = String(legacy ? 1 : d.scale);
      if (!cinema) root.style.setProperty("--ex-scale", normalScale);
    }
  });

  /* ---- <ex-table> : data sample with a mandatory provenance badge -------------- */
  function renderTable(node) {
    if (node.__ex) return;
    node.__ex = true;
    var table = node.querySelector(":scope > table");
    if (table) {
      var wrap = el("div", "ex-scroll");
      node.replaceChild(wrap, table);
      wrap.appendChild(table);
    }
    var badge = el("div", "ex-badge");
    node.insertBefore(badge, node.firstChild);
    var cap = node.getAttribute("caption");
    if (cap) node.appendChild(el("div", "ex-cap", cap));
    labelTable(node);
  }
  function labelTable(node) {
    labelBadge(node);
  }
  function labelBadge(node) {
    var badge = node.querySelector(":scope > .ex-badge");
    if (!badge) return;
    var src = node.getAttribute("source");
    badge.textContent = "";
    badge.appendChild(el("b", null, src === "real" || src === "illustrative" ? t(src) : t("undeclared")));
    var origin = node.getAttribute("origin"), at = node.getAttribute("at");
    if (origin) badge.appendChild(el("span", null, t("from") + " " + origin));
    if (at) badge.appendChild(el("span", null, t("at") + " " + at));
  }
  function renderBadge(node) {
    node.insertBefore(el("div", "ex-badge"), node.firstChild);
    labelBadge(node);
  }

  /* ---- <ex-stage> : collapsible stage; numbering and the rail are CSS --------- */
  function renderStage(node) {
    if (node.__ex) return;
    node.__ex = true;
    var body = el("div", "ex-body");
    var io = el("div", "ex-io");
    var ins = [], outs = [], rest = [];
    Array.prototype.slice.call(node.childNodes).forEach(function (c) {
      var name = c.nodeType === 1 ? c.tagName.toLowerCase() : "";
      (name === "ex-in" ? ins : name === "ex-out" ? outs : rest).push(c);
    });
    ins.concat(outs).forEach(function (c) { io.appendChild(c); });
    if (io.childNodes.length) body.appendChild(io);
    rest.forEach(function (c) { body.appendChild(c); });

    var head = el("button", "ex-head");
    head.type = "button";
    head.appendChild(el("span", "ex-title", node.getAttribute("title") || ""));
    if (node.getAttribute("tag")) head.appendChild(el("span", "ex-tag", node.getAttribute("tag")));
    head.appendChild(el("span", "ex-caret", "▾"));
    node.removeAttribute("title");     // otherwise the browser shows it as a hover tooltip
    node.appendChild(head);
    node.appendChild(body);

    function set(open) { node.setAttribute("data-open", String(open)); head.setAttribute("aria-expanded", String(open)); }
    set(true);
    head.addEventListener("click", function () { set(node.getAttribute("data-open") === "false"); });
  }

  /* ---- <ex-compare> : highlight what changed between the two sides ----------- */
  var TOKEN = /\s+|[A-Za-z0-9_]+|[^\sA-Za-z0-9_]/g;
  function tokens(s) { return s.match(TOKEN) || []; }
  function lcsKeep(a, b) {            // which tokens of a and b are NOT part of the common subsequence
    var n = a.length, m = b.length, keepA = new Array(n).fill(false), keepB = new Array(m).fill(false);
    if (n * m > 250000) return null;  // too large to diff cheaply: show plain text
    var dp = [], i, j;
    for (i = 0; i <= n; i++) dp.push(new Uint16Array(m + 1));
    for (i = n - 1; i >= 0; i--) for (j = m - 1; j >= 0; j--)
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    i = 0; j = 0;
    while (i < n && j < m) {
      if (a[i] === b[j]) { keepA[i] = keepB[j] = true; i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) i++;
      else j++;
    }
    return { a: keepA, b: keepB };
  }
  function paint(side, toks, keep, mark) {
    var pre = el("pre");
    var run = "", changed = null;
    function flush() {
      if (!run) return;
      if (changed) { var m = document.createElement(mark); m.textContent = run; pre.appendChild(m); }
      else pre.appendChild(document.createTextNode(run));
      run = "";
    }
    toks.forEach(function (tok, i) {
      var isChange = keep ? !keep[i] && !/^\s+$/.test(tok) : false;
      if (changed === null) changed = isChange;
      if (isChange !== changed && !/^\s+$/.test(tok)) { flush(); changed = isChange; }
      run += tok;
    });
    flush();
    side.textContent = "";
    side.appendChild(pre);
  }
  function renderCompare(node) {
    if (node.__ex) return;
    node.__ex = true;
    var before = node.querySelector(":scope > ex-before"), after = node.querySelector(":scope > ex-after");
    if (!before || !after) return;
    var a = tokens(before.textContent.replace(/^\n+|\s+$/g, "")), b = tokens(after.textContent.replace(/^\n+|\s+$/g, ""));
    var keep = lcsKeep(a, b);
    paint(before, a, keep && keep.a, "del");
    paint(after, b, keep && keep.b, "ins");
  }

  function relabel() {
    // Every badge and every string the kit built at render time, not only the table and chart badges.
    document.querySelectorAll("ex-table, ex-chart, ex-anim, ex-scene").forEach(labelBadge);
    document.querySelectorAll("ex-scene").forEach(function (node) { if (node.__scene) node.__scene.relabel(); });
    document.querySelectorAll("ex-anim").forEach(function (node) { if (node.__anim) node.__anim.draw(); });
    document.querySelectorAll(".ex-missing").forEach(function (n) { n.textContent = t("missing"); });
    var launch = document.querySelector(".ex-cinema-launch");
    if (launch) {
      launch.title = t("cinemaHint");
      launch.setAttribute("aria-label", t("cinema") + " — " + t("cinemaHint"));
      if (launch.lastElementChild) launch.lastElementChild.textContent = t("cinema");
    }
    updateCinemaNav();
  }

  /* ---- baked media: <ex-anim> and <ex-chart> -------------------------------
   * The reader never fetches anything: pack inlines every asset into a JSON registry under
   * #atlas-media-registry, and the elements name an entry with src="atlas-media:<name>". */
  var MEDIA = "atlas-media:";
  var registry = null;

  function mediaFor(node) {
    var ref = (node.getAttribute("src") || "").trim();
    if (ref.indexOf(MEDIA) !== 0) return null;
    if (!registry) {
      registry = {};
      var box = document.getElementById("atlas-media-registry");
      if (box) {
        try { registry = JSON.parse(box.textContent || "{}") || {}; } catch (e) { registry = {}; }
      }
    }
    return registry[ref.slice(MEDIA.length)] || null;
  }
  function mediaMissing(node) {
    node.appendChild(el("p", "ex-missing", t("missing")));
  }
  function prefersReduced() {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }
  function currentTheme() {
    var attr = root.getAttribute("data-theme");
    if (attr === "light" || attr === "dark") return attr;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  /* ---- <ex-anim> : a baked frame animation, played here ------------------- */
  function renderAnim(node) {
    if (node.__ex) return;
    node.__ex = true;
    var m = mediaFor(node);
    if (!m || m.kind !== "anim") { mediaMissing(node); renderBadge(node); return; }
    var fig = el("figure", "ex-anim");
    var view = el("div", "ex-anim-view");
    view.style.aspectRatio = m.width + " / " + m.height;
    var canvas = document.createElement("canvas");
    canvas.setAttribute("role", "img");
    view.appendChild(canvas);
    var bar = el("div", "ex-anim-bar");
    var play = el("button", "ex-play");
    play.type = "button";
    var scrub = document.createElement("input");
    scrub.type = "range";
    scrub.className = "ex-scrub";
    scrub.min = "0";
    scrub.max = String(Math.max(0, m.frames - 1));
    scrub.step = "1";
    scrub.value = "0";
    var count = el("span", "ex-count");
    bar.appendChild(play);
    bar.appendChild(scrub);
    bar.appendChild(count);
    fig.appendChild(view);
    fig.appendChild(bar);
    var cap = el("figcaption", "ex-cap");
    fig.appendChild(cap);
    node.appendChild(fig);
    renderBadge(node);

    var img = new Image(), ready = false, frame = 0, playing = false, raf = 0, last = 0, acc = 0;
    var captions = m.captions || [], fallback = node.getAttribute("caption") || "", loop = node.hasAttribute("loop");
    var step = m.ms || Math.max(16, Math.round(1000 / (m.fps || 12)));

    function caption() { return captions[frame] || fallback; }
    function draw() {
      var dpr = window.devicePixelRatio || 1;
      var w = view.clientWidth || m.width;
      var h = Math.round(w * m.height / Math.max(1, m.width));
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        canvas.style.width = w + "px";
        canvas.style.height = h + "px";
      }
      var ctx = canvas.getContext("2d");
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (ready) {
        var sx = (frame % m.columns) * m.width, sy = Math.floor(frame / m.columns) * m.height;
        ctx.drawImage(img, sx, sy, m.width, m.height, 0, 0, canvas.width, canvas.height);
      }
      // Touch a node only when its value changes: draw() also runs on resize and on a language switch.
      var text = caption();
      if (canvas.getAttribute("aria-label") !== text) canvas.setAttribute("aria-label", text);
      if (cap.textContent !== text) cap.textContent = text;
      var at = String(frame);
      if (scrub.value !== at) scrub.value = at;
      var counter = (frame + 1) + " / " + m.frames;
      if (count.textContent !== counter) count.textContent = counter;
      var icon = playing ? "❚❚" : "▶";
      if (play.textContent !== icon) play.textContent = icon;
      var label = (playing ? t("pause") : t("play")) + " · " + t("frame") + " " + (frame + 1);
      if (play.getAttribute("aria-label") !== label) play.setAttribute("aria-label", label);
      var frameLabel = t("frame");
      if (scrub.getAttribute("aria-label") !== frameLabel) scrub.setAttribute("aria-label", frameLabel);
    }
    function setFrame(i) { frame = (i + m.frames) % m.frames; draw(); }
    function stop() { playing = false; cancelAnimationFrame(raf); raf = 0; draw(); }
    function tick(now) {
      if (!playing) return;
      if (!last) last = now;
      acc += now - last;
      last = now;
      var before = frame;
      while (acc >= (m.durations ? m.durations[frame] : step)) {
        acc -= m.durations ? m.durations[frame] : step;
        if (frame + 1 >= m.frames && !loop) { frame = m.frames - 1; acc = 0; stop(); return; }
        frame = (frame + 1) % m.frames;
      }
      if (frame !== before) draw();     // the sprite changes at m.fps, not at the display's refresh rate
      raf = requestAnimationFrame(tick);
    }
    function start() {
      if (playing) return;
      if (!loop && frame + 1 >= m.frames) frame = 0;
      playing = true;
      last = 0;
      acc = 0;
      raf = requestAnimationFrame(tick);
      draw();
    }
    play.addEventListener("click", function () { if (playing) stop(); else start(); });
    scrub.addEventListener("input", function () { var next = Number(scrub.value); stop(); setFrame(next); });
    view.addEventListener("click", function () { if (playing) stop(); else start(); });
    img.onload = function () { ready = true; draw(); };
    img.src = m.sheet;
    node.__anim = { el: node, draw: draw, stop: stop };

    if (typeof ResizeObserver === "function") new ResizeObserver(function () { draw(); }).observe(view);
    var resume = false;             // it was playing when it scrolled out of view
    if (typeof IntersectionObserver === "function") {
      new IntersectionObserver(function (entries) {
        if (!entries[entries.length - 1].isIntersecting) {
          if (playing) { resume = true; stop(); }
        } else if (resume) { resume = false; start(); }
      }).observe(view);
    }
    document.addEventListener("visibilitychange", function () { if (document.hidden && playing) stop(); });
    draw();
    if (node.hasAttribute("autoplay") && !prefersReduced()) start();
  }

  /* ---- <ex-scene> : a click-through diagram, drawn here -------------------
   * Everything in a scene is live SVG built from numbers: the reader clicks a step, the diagram changes, and the line
   * under it says what changed. No pixels of text, so it follows the theme, the language and the text size. */
  var SVGNS = "http://www.w3.org/2000/svg";
  var sceneSeq = 0;

  function svgEl(name, attrs) {
    var n = document.createElementNS(SVGNS, name);
    if (attrs) Object.keys(attrs).forEach(function (k) { if (attrs[k] != null) n.setAttribute(k, String(attrs[k])); });
    return n;
  }

  function renderScene(node) {
    if (node.__ex) return;
    node.__ex = true;
    var m = mediaFor(node);
    if (!m || m.kind !== "scene" || !m.scene) { mediaMissing(node); renderBadge(node); return; }
    var scene = m.scene, W = scene.size[0], H = scene.size[1];
    var uid = "ex-arrow-" + (++sceneSeq);

    var fig = el("figure", "ex-scene");
    fig.tabIndex = 0;
    fig.setAttribute("role", "group");
    fig.setAttribute("aria-label", node.getAttribute("caption") || "");
    var stage = el("div", "ex-scene-stage");
    var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "group", "aria-label": node.getAttribute("caption") || "" });
    var defs = svgEl("defs");
    var marker = svgEl("marker", { id: uid, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6, markerHeight: 6,
                                  orient: "auto-start-reverse" });
    marker.appendChild(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "ex-arrow-head" }));
    defs.appendChild(marker);
    var markerOn = svgEl("marker", { id: uid + "-on", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6.5, markerHeight: 6.5,
                                     orient: "auto-start-reverse" });
    markerOn.appendChild(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "ex-arrow-head is-on" }));
    defs.appendChild(markerOn);
    svg.appendChild(defs);
    var gEdges = svgEl("g", { class: "ex-edges" });
    var gNodes = svgEl("g", { class: "ex-nodes" });
    var gEdgeLabels = svgEl("g", { class: "ex-edge-labels" });
    svg.appendChild(gEdges);
    svg.appendChild(gNodes);
    svg.appendChild(gEdgeLabels);
    stage.appendChild(svg);
    fig.appendChild(stage);

    var refs = {};
    scene.nodes.forEach(function (n) {
      var g = svgEl("g", { "data-id": n.id, class: "ex-node k-" + n.kind + " t-" + n.tone + (n.dashed ? " is-dashed" : "") });
      var shape = null, fill = null, sub = null, overlay = null, clip = null, sep = null, rowsG = null, badgeG = null;
      var label = svgEl("text", { class: "ex-label", "dominant-baseline": "middle" });
      if (n.kind === "label") {
        label.setAttribute("text-anchor", "middle");
        g.appendChild(label);
      } else if (n.kind === "dot") {
        shape = svgEl("circle", { class: "ex-shape" });
        label.setAttribute("text-anchor", "middle");
        g.appendChild(shape);
        g.appendChild(label);
      } else if (n.kind === "bar") {
        shape = svgEl("rect", { rx: 3, class: "ex-track" });
        fill = svgEl("rect", { rx: 3, class: "ex-fill" });
        g.appendChild(shape);
        g.appendChild(fill);
        g.appendChild(label);
        clip = svgEl("rect");
        var clipPath = svgEl("clipPath", { id: uid + "-fill-" + n.id });
        clipPath.appendChild(clip);
        defs.appendChild(clipPath);
        overlay = svgEl("text", { class: "ex-label ex-on-fill", "dominant-baseline": "middle", "aria-hidden": "true" });
        overlay.setAttribute("clip-path", "url(#" + uid + "-fill-" + n.id + ")");
        g.appendChild(overlay);
      } else if (n.kind === "record" || n.kind === "list") {
        shape = svgEl("rect", { rx: 7, class: "ex-shape" });
        sep = svgEl("line", { class: "ex-rec-sep" });
        rowsG = svgEl("g", { class: "ex-rows" });
        g.appendChild(shape);
        g.appendChild(sep);
        g.appendChild(label);
        g.appendChild(rowsG);
      } else {
        shape = svgEl("rect", { rx: n.kind === "chip" ? 9 : 6, class: "ex-shape" });
        label.setAttribute("text-anchor", "middle");
        g.appendChild(shape);
        g.appendChild(label);
      }
      label.textContent = n.text || "";
      if (overlay) overlay.textContent = n.text || "";
      if (n.sub) {
        sub = svgEl("text", { class: "ex-sub", "text-anchor": n.kind === "record" || n.kind === "list" ? "start" : "middle", "dominant-baseline": "middle" });
        sub.textContent = n.sub;
        g.appendChild(sub);
      }
      if (n.kind !== "label" && n.kind !== "dot") {
        badgeG = svgEl("g", { class: "ex-node-badge is-hidden" });
        g.appendChild(badgeG);
      }
      gNodes.appendChild(g);
      refs[n.id] = { node: n, g: g, shape: shape, fill: fill, label: label, sub: sub, overlay: overlay, clip: clip, sep: sep, rowsG: rowsG, badgeG: badgeG };
      layout(refs[n.id], n.size[0], n.size[1]);
    });

    function headerH(r) {
      return (r.node.kind === "record" || r.node.kind === "list") ? (r.sub && r.sub.style.display !== "none" ? 44 : 30) : 0;
    }

    /* Place a node for a given size. The group's transform carries `at`, so everything here is in its own frame. */
    function layout(r, w, h) {
      var at = r.node.at, cy = at[1] + h / 2;
      if (r.shape && r.node.kind === "dot") {
        r.shape.setAttribute("cx", at[0] + w / 2);
        r.shape.setAttribute("cy", cy);
        r.shape.setAttribute("r", Math.max(3, w / 2));
      } else if (r.shape) {
        r.shape.setAttribute("x", at[0]);
        r.shape.setAttribute("y", at[1]);
        r.shape.setAttribute("width", Math.max(2, w));
        r.shape.setAttribute("height", Math.max(2, h));
        if (r.node.kind === "chip") r.shape.setAttribute("rx", Math.round(Math.max(10, h / 2)));
      }
      if (r.fill) {
        r.fill.setAttribute("x", at[0]);
        r.fill.setAttribute("y", at[1]);
        r.fill.setAttribute("height", Math.max(2, h));
      }
      if (r.node.kind === "label") {
        r.label.setAttribute("x", at[0]);
        r.label.setAttribute("y", cy);
      } else if (r.node.kind === "bar") {
        r.label.setAttribute("x", at[0] + 6);
        r.label.setAttribute("y", cy + 1);
        if (r.overlay) {
          r.overlay.setAttribute("x", at[0] + 6);
          r.overlay.setAttribute("y", cy + 1);
          r.clip.setAttribute("x", at[0]);
          r.clip.setAttribute("y", at[1]);
          r.clip.setAttribute("height", Math.max(2, h));
        }
      } else if (r.node.kind === "record" || r.node.kind === "list") {
        var hh = headerH(r);
        r.label.setAttribute("x", at[0] + 10);
        r.label.setAttribute("y", at[1] + 15);
        if (r.sub) { r.sub.setAttribute("x", at[0] + 10); r.sub.setAttribute("y", at[1] + 32); }
        if (r.sep) {
          r.sep.setAttribute("x1", at[0]); r.sep.setAttribute("x2", at[0] + w);
          r.sep.setAttribute("y1", at[1] + hh - 1); r.sep.setAttribute("y2", at[1] + hh - 1);
        }
      } else {
        r.label.setAttribute("x", at[0] + w / 2);
        r.label.setAttribute("y", r.sub ? cy - 5 : cy);
        if (r.sub) {
          r.sub.setAttribute("x", at[0] + w / 2);
          r.sub.setAttribute("y", cy + 9);
        }
      }
      r.w = w;
      r.h = h;
    }

    function paintRows(r, rows) {
      if (!r.rowsG) return;
      r.rowsG.textContent = "";
      var x = r.node.at[0], ry = r.node.at[1] + headerH(r) + 5, w = r.w;
      (rows || []).forEach(function (row) {
        var tn = row.tone || "default";
        var lines = (row.lines && row.lines.length) ? row.lines : [row.v || ""];
        var stacked = !!row.stacked || (row.k && lines.length > 1);
        var rh = row.k ? (stacked ? 16 + lines.length * 15 + 8 : 26) : (lines.length * 15 + 10);
        r.rowsG.appendChild(svgEl("rect", { x: x + 6, y: ry, width: Math.max(4, w - 12), height: rh, rx: 4, class: "ex-row-bg rt-" + tn }));
        if (row.k && !stacked) {
          var tk = svgEl("text", { x: x + 12, y: ry + rh / 2, class: "ex-row-k rt-" + tn, "dominant-baseline": "middle" });
          tk.textContent = row.k;
          r.rowsG.appendChild(tk);
          var tv = svgEl("text", { x: x + w - 12, y: ry + rh / 2, "text-anchor": "end", class: "ex-row-v rt-" + tn, "dominant-baseline": "middle" });
          tv.textContent = lines[0];
          r.rowsG.appendChild(tv);
        } else if (row.k && stacked) {
          var tks = svgEl("text", { x: x + 12, y: ry + 11, class: "ex-row-k rt-" + tn, "dominant-baseline": "middle" });
          tks.textContent = row.k;
          r.rowsG.appendChild(tks);
          lines.forEach(function (ln, li) {
            var tvl = svgEl("text", { x: x + 12, y: ry + 26 + li * 15, class: "ex-row-v rt-" + tn, "dominant-baseline": "middle" });
            tvl.textContent = ln;
            r.rowsG.appendChild(tvl);
          });
        } else {
          lines.forEach(function (ln, li) {
            var ti = svgEl("text", { x: x + 12, y: ry + 12 + li * 15, class: "ex-row-v rt-" + tn, "dominant-baseline": "middle" });
            ti.textContent = ln;
            r.rowsG.appendChild(ti);
          });
        }
        ry += rh + 4;
      });
    }

    function paintBadge(r, b) {
      if (!r.badgeG) return;
      r.badgeG.textContent = "";
      if (!b || !b.text) { r.badgeG.setAttribute("class", "ex-node-badge is-hidden"); return; }
      var tn = b.tone || "accent";
      r.badgeG.setAttribute("class", "ex-node-badge bt-" + tn);
      var units = 0;
      for (var i = 0; i < b.text.length; i++) units += b.text.charCodeAt(i) > 127 ? 1.9 : 1;
      var bw = Math.max(44, Math.round(units * 6.8 + 16)), bh = 18;
      var bx = r.node.at[0] + r.w - bw - 6, by = r.node.at[1] - 9;
      r.badgeG.appendChild(svgEl("rect", { x: bx, y: by, width: bw, height: bh, rx: 9, class: "ex-badge-pill bt-" + tn }));
      var bt = svgEl("text", { x: bx + bw / 2, y: by + bh / 2 + 0.5, "text-anchor": "middle", "dominant-baseline": "middle", class: "ex-badge-txt bt-" + tn });
      bt.textContent = b.text;
      r.badgeG.appendChild(bt);
    }

    /* An edge end is either a node id or a point, so a bracket or a leader line can sit anywhere. */
    function endBox(ref, st) {
      if (ref && typeof ref === "object") return { at: [Number(ref[0]), Number(ref[1])], size: [0, 0] };
      return { at: st.at[ref], size: [st.size[ref][0], st.size[ref][1]] };
    }

    function borderPoint(box, toward) {
      var x = box.at[0], y = box.at[1], w = box.size[0], h = box.size[1], cx = x + w / 2, cy = y + h / 2;
      if (!w && !h) return [x, y];
      var dx = toward[0] - cx, dy = toward[1] - cy;
      if (!dx && !dy) return [cx, cy];
      var sx = dx ? (w / 2) / Math.abs(dx) : 1e9, sy = dy ? (h / 2) / Math.abs(dy) : 1e9;
      var t = Math.min(sx, sy);
      return [cx + dx * t, cy + dy * t];
    }

    var edges = scene.edges.map(function (e, idx) {
      var path = svgEl("path", {
        "data-from": typeof e.from === "string" ? e.from : "",
        "data-to": typeof e.to === "string" ? e.to : "",
        class: "ex-edge" + (e.dashed ? " ex-dashed" : ""), "marker-end": "url(#" + uid + ")"
      });
      gEdges.appendChild(path);
      var labelG = null, labelBg = null, label = null;
      if (e.label) {
        labelG = svgEl("g", { class: "ex-elabel-g" });
        labelBg = svgEl("rect", { rx: 8, class: "ex-elabel-bg" });
        label = svgEl("text", { class: "ex-edge-label", "text-anchor": "middle", "dominant-baseline": "middle" });
        label.textContent = e.label;
        labelG.appendChild(labelBg);
        labelG.appendChild(label);
        gEdgeLabels.appendChild(labelG);
      }
      return { idx: idx, edge: e, path: path, labelG: labelG, labelBg: labelBg, label: label };
    });

    // A node nobody shows or hides is scaffolding: visible from the first step.
    var mentioned = {};
    scene.steps.forEach(function (s) {
      (s.show || []).forEach(function (id) { mentioned[id] = 1; });
      (s.hide || []).forEach(function (id) { mentioned[id] = 1; });
    });
    function stateAt(k) {
      var st = { visible: {}, at: {}, size: {}, text: {}, sub: {}, value: {}, tone: {}, rows: {}, badge: {}, focus: null, activeEdges: null };
      scene.nodes.forEach(function (n) {
        st.visible[n.id] = !mentioned[n.id];
        st.at[n.id] = n.at.slice();
        st.size[n.id] = n.size.slice();
        st.text[n.id] = n.text || "";
        st.sub[n.id] = n.sub;
        st.value[n.id] = n.value;
        st.tone[n.id] = n.tone;
        if (n.rows) st.rows[n.id] = n.rows;
        if (n.badge) st.badge[n.id] = n.badge;
      });
      for (var i = 0; i <= k; i++) {
        var s = scene.steps[i];
        (s.show || []).forEach(function (id) { st.visible[id] = true; });
        (s.hide || []).forEach(function (id) { st.visible[id] = false; });
        Object.keys(s.move || {}).forEach(function (id) { st.at[id] = s.move[id].slice(); });
        Object.keys(s.size || {}).forEach(function (id) { st.size[id] = s.size[id].slice(); });
        Object.keys(s.text || {}).forEach(function (id) { st.text[id] = s.text[id]; });
        Object.keys(s.sub || {}).forEach(function (id) { st.sub[id] = s.sub[id]; });
        Object.keys(s.value || {}).forEach(function (id) { st.value[id] = s.value[id]; });
        Object.keys(s.tone || {}).forEach(function (id) { st.tone[id] = s.tone[id]; });
        Object.keys(s.rows || {}).forEach(function (id) { st.rows[id] = s.rows[id]; });
        Object.keys(s.badge || {}).forEach(function (id) { st.badge[id] = s.badge[id]; });
        if (s.focus !== null && s.focus !== undefined) {
          st.focus = s.focus.length ? s.focus.slice() : null;
        } else if (i === k && st.focus) {
          var touched = [].concat(s.show || [], Object.keys(s.move || {}), Object.keys(s.rows || {}),
                                  Object.keys(s.text || {}), Object.keys(s.sub || {}), Object.keys(s.tone || {}), Object.keys(s.badge || {}));
          touched.forEach(function (id) { if (st.visible[id] && st.focus.indexOf(id) < 0) st.focus.push(id); });
        }
        st.activeEdges = (i === k && Array.isArray(s.active_edges)) ? s.active_edges : null;
      }
      return st;
    }

    var capTitle = el("b"), capDetail = el("span");
    var cap = el("figcaption", "ex-scene-cap");
    cap.setAttribute("aria-live", "polite");
    cap.appendChild(capTitle);
    cap.appendChild(capDetail);
    var prev = el("button", "ex-prev", "‹");
    prev.type = "button";
    var next = el("button", "ex-next", t("next"));
    next.type = "button";
    var readBtn = el("button", "ex-read");
    readBtn.type = "button";
    var count = el("span", "ex-count");
    var dots = el("div", "ex-scene-dots");
    var dotEls = scene.steps.map(function (s, i) {
      var d = el("button", "ex-dot");
      d.type = "button";
      d.setAttribute("aria-label", (i + 1) + ". " + s.title);
      d.addEventListener("click", function (e) { e.stopPropagation(); show(i); });
      dots.appendChild(d);
      return d;
    });
    var bar = el("div", "ex-scene-bar");
    bar.appendChild(prev);
    bar.appendChild(dots);
    bar.appendChild(next);
    bar.appendChild(readBtn);
    bar.appendChild(count);
    fig.appendChild(cap);
    fig.appendChild(bar);
    node.appendChild(fig);
    renderBadge(node);

    var current = 0;
    function syncReadBtn() {
      var on = inlineSpeech.on && inlineSpeech.frames === node.__scene;
      var speaking = on && inlineSpeech.speaking;
      readBtn.textContent = "🔊 " + t(speaking ? "readSpeaking" : on ? "readArmed" : "readStep");
      readBtn.className = "ex-read" + (on ? " is-on" : "") + (speaking ? " is-speaking" : "");
      readBtn.setAttribute("aria-pressed", on ? "true" : "false");
      readBtn.title = t(on ? "readStopHint" : "readStepHint");
    }
    readBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      if (inlineSpeech.on && inlineSpeech.frames === node.__scene) {
        stopInlineSpeech();
      } else {
        stopInlineSpeech();
        inlineSpeech.on = true;
        inlineSpeech.frames = node.__scene;
        inlineSpeech.syncBtn = syncReadBtn;
        syncReadBtn();
        whenVoices(function () {
          if (inlineSpeech.on && inlineSpeech.frames === node.__scene && !cinema) {
            speakInlineFrame(node.__scene, current);
          }
        });
      }
    });
    function show(k) {
      current = Math.max(0, Math.min(scene.steps.length - 1, k));
      var st = stateAt(current);
      // Sync focused boxes and active edges together so an active edge never connects to an unlit box,
      // and connected focused boxes never leave a stranded dead edge between them.
      var visEdges = edges.filter(function (e) {
        return (typeof e.edge.from === "object" || st.visible[e.edge.from]) &&
               (typeof e.edge.to === "object" || st.visible[e.edge.to]);
      });
      var origFocus = null;
      if (st.focus && st.focus.length) {
        origFocus = {};
        st.focus.forEach(function (id) { if (st.visible[id]) origFocus[id] = 1; });
      }
      var activeSet = {};
      if (st.activeEdges !== null) {
        st.activeEdges.forEach(function (idx) { activeSet[idx] = 1; });
        if (origFocus && st.activeEdges.length > 0) {
          var deg = {};
          visEdges.forEach(function (e) {
            if (activeSet[e.idx]) { deg[e.edge.from] = 1; deg[e.edge.to] = 1; }
          });
          visEdges.forEach(function (e) {
            if (!e.edge.dashed && origFocus[e.edge.from] && origFocus[e.edge.to] && (!deg[e.edge.from] || !deg[e.edge.to])) {
              activeSet[e.idx] = 1;
              deg[e.edge.from] = 1;
              deg[e.edge.to] = 1;
            }
          });
        }
      } else if (origFocus) {
        visEdges.forEach(function (e) {
          if (origFocus[e.edge.from] && origFocus[e.edge.to]) activeSet[e.idx] = 1;
        });
      } else {
        visEdges.forEach(function (e) { activeSet[e.idx] = 1; });
      }
      var hasSpot = !!(origFocus || (st.activeEdges && st.activeEdges.length));
      var focusSet = hasSpot ? {} : null;
      if (focusSet) {
        if (origFocus) Object.keys(origFocus).forEach(function (id) { focusSet[id] = 1; });
        visEdges.forEach(function (e) {
          if (activeSet[e.idx]) {
            if (typeof e.edge.from === "string") focusSet[e.edge.from] = 1;
            if (typeof e.edge.to === "string") focusSet[e.edge.to] = 1;
          }
        });
      }
      scene.nodes.forEach(function (n) {
        var r = refs[n.id], at = st.at[n.id], visible = st.visible[n.id];
        var isFoc = visible && focusSet && !!focusSet[n.id];
        var dim = visible && focusSet && !focusSet[n.id];
        r.g.setAttribute("class", "ex-node k-" + n.kind + " t-" + st.tone[n.id] + (n.dashed ? " is-dashed" : "") +
                                  (visible ? "" : " is-hidden") + (isFoc ? " is-focus" : "") + (dim ? " is-dim" : ""));
        r.g.style.transform = "translate(" + (at[0] - n.at[0]) + "px," + (at[1] - n.at[1]) + "px)";
        layout(r, st.size[n.id][0], st.size[n.id][1]);
        if (r.label.textContent !== st.text[n.id]) r.label.textContent = st.text[n.id];
        if (r.overlay && r.overlay.textContent !== st.text[n.id]) r.overlay.textContent = st.text[n.id];
        if (r.sub) {
          var sub = st.sub[n.id] == null ? "" : st.sub[n.id];
          if (r.sub.textContent !== sub) r.sub.textContent = sub;
          r.sub.style.display = sub ? "" : "none";
        }
        if (r.fill) {
          var value = st.value[n.id] == null ? 1 : st.value[n.id];
          var width = Math.max(0, st.size[n.id][0] * value);
          r.fill.setAttribute("width", width);
          if (r.clip) r.clip.setAttribute("width", width);
        }
        if (r.rowsG) paintRows(r, st.rows[n.id]);
        if (r.badgeG) paintBadge(r, st.badge[n.id]);
      });
      var placedPills = [];
      var nodeRects = [];
      scene.nodes.forEach(function (n) {
        if (!st.visible[n.id] || n.kind === "label") return;
        var s = st.size[n.id], a = st.at[n.id];
        if (s[0] > 2 && s[1] > 2) nodeRects.push({ x: a[0] + s[0] / 2, y: a[1] + s[1] / 2, w: s[0], h: s[1] });
      });
      function pillPenalty(cx, cy, pw, ph) {
        var pen = 0, i, o, ox, oy;
        for (i = 0; i < placedPills.length; i++) {
          o = placedPills[i];
          ox = (pw + o.w) / 2 + 4 - Math.abs(cx - o.x);
          oy = (ph + o.h) / 2 + 3 - Math.abs(cy - o.y);
          if (ox > 0 && oy > 0) pen += ox * oy * 2;
        }
        for (i = 0; i < nodeRects.length; i++) {
          o = nodeRects[i];
          ox = (pw + o.w) / 2 + 5 - Math.abs(cx - o.x);
          oy = (ph + o.h) / 2 + 5 - Math.abs(cy - o.y);
          if (ox > 0 && oy > 0) pen += ox * oy;
        }
        return pen;
      }
      edges.forEach(function (e) {
        var a = endBox(e.edge.from, st), b = endBox(e.edge.to, st);
        var ca = [a.at[0] + a.size[0] / 2, a.at[1] + a.size[1] / 2];
        var cb = [b.at[0] + b.size[0] / 2, b.at[1] + b.size[1] / 2];
        var dx = cb[0] - ca[0], dy = cb[1] - ca[1], dist = Math.hypot(dx, dy) || 1;
        var bend = Number(e.edge.bend || 0);
        var ctrl = [(ca[0] + cb[0]) / 2 - (dy / dist) * bend, (ca[1] + cb[1]) / 2 + (dx / dist) * bend];
        var p1 = borderPoint(a, bend ? ctrl : cb), p2 = borderPoint(b, bend ? ctrl : ca);
        var visible = (typeof e.edge.from === "object" || st.visible[e.edge.from]) &&
                      (typeof e.edge.to === "object" || st.visible[e.edge.to]);
        var active = visible && !!activeSet[e.idx];
        var d = bend ? ("M " + p1[0] + " " + p1[1] + " Q " + ctrl[0] + " " + ctrl[1] + " " + p2[0] + " " + p2[1])
                     : ("M " + p1[0] + " " + p1[1] + " L " + p2[0] + " " + p2[1]);
        e.path.setAttribute("d", d);
        e.path.setAttribute("marker-end", "url(#" + uid + (active && hasSpot ? "-on" : "") + ")");
        e.path.setAttribute("class", "ex-edge" + (e.edge.dashed ? " ex-dashed" : "") +
                            (visible ? (active ? (hasSpot ? " is-active" : "") : " is-dim") : " is-hidden"));
        if (e.labelG) {
          var showLab = visible && active;
          e.labelG.setAttribute("class", "ex-elabel-g" + (showLab ? (hasSpot ? " is-active" : "") : " is-hidden"));
          if (showLab) {
            var lns = (e.edge.lines && e.edge.lines.length) ? e.edge.lines : [e.edge.label || ""];
            var maxU = 0;
            lns.forEach(function (ln) {
              var u = 0;
              for (var ci = 0; ci < ln.length; ci++) u += ln.charCodeAt(ci) > 127 ? 1.95 : 1;
              if (u > maxU) maxU = u;
            });
            var pw = Math.min(W - 16, Math.max(40, Math.round(maxU * 6.4 + 16))), ph = lns.length * 14 + 6;
            var ts = [0.5, 0.38, 0.62, 0.28, 0.72], offs = [[0, 0], [0, -22], [0, 22], [-26, 0], [26, 0], [0, -40], [0, 40]];
            var bestX = (p1[0] + p2[0]) / 2, bestY = (p1[1] + p2[1]) / 2, bestPen = 1e12;
            outer: for (var oi = 0; oi < offs.length; oi++) {
              for (var ti = 0; ti < ts.length; ti++) {
                var t = ts[ti], u = 1 - t;
                var cx = (bend ? (u * u * p1[0] + 2 * u * t * ctrl[0] + t * t * p2[0]) : (p1[0] * u + p2[0] * t)) + offs[oi][0];
                var cy = (bend ? (u * u * p1[1] + 2 * u * t * ctrl[1] + t * t * p2[1]) : (p1[1] * u + p2[1] * t)) + offs[oi][1];
                cx = Math.max(pw / 2 + 6, Math.min(W - pw / 2 - 6, cx));
                cy = Math.max(ph / 2 + 4, Math.min(H - ph / 2 - 4, cy));
                var pen = pillPenalty(cx, cy, pw, ph);
                if (pen < bestPen) { bestPen = pen; bestX = cx; bestY = cy; }
                if (pen === 0) break outer;
              }
            }
            var lx = bestX, ly = bestY;
            placedPills.push({ x: lx, y: ly, w: pw, h: ph });
            e.labelBg.setAttribute("x", lx - pw / 2);
            e.labelBg.setAttribute("y", ly - ph / 2);
            e.labelBg.setAttribute("width", pw);
            e.labelBg.setAttribute("height", ph);
            e.label.textContent = "";
            e.label.setAttribute("x", lx);
            e.label.setAttribute("y", ly - (lns.length - 1) * 7 + 0.5);
            lns.forEach(function (ln, li) {
              var ts = svgEl("tspan", { x: lx, dy: li === 0 ? "0" : "14" });
              ts.textContent = ln;
              e.label.appendChild(ts);
            });
          }
        }
      });
      var step = scene.steps[current];
      capTitle.textContent = step.title;
      capDetail.textContent = step.detail || (current === 0 ? t("sceneHint") : "");
      count.textContent = (current + 1) + " / " + scene.steps.length;
      prev.disabled = current === 0;
      next.disabled = current === scene.steps.length - 1;
      dotEls.forEach(function (d, i) {
        d.setAttribute("aria-current", i === current ? "true" : "false");
        d.className = "ex-dot" + (i === current ? " is-on" : i < current ? " is-done" : "");
      });
      fig.setAttribute("data-step", String(current + 1));
      post({ type: "atlas:step", step: current, total: scene.steps.length, title: step.title || "", code: step.code || null });
      if (!inCinema() && inlineSpeech.on && inlineSpeech.frames === node.__scene) {
        speakInlineFrame(node.__scene, current);
      }
    }
    function inCinema() { return !!(fig.closest && fig.closest(".ex-cinema")); }
    prev.addEventListener("click", function (e) { e.stopPropagation(); show(current - 1); });
    next.addEventListener("click", function (e) { e.stopPropagation(); show(current + 1); });
    stage.addEventListener("click", function () { if (!inCinema()) show(current + 1); });
    fig.addEventListener("keydown", function (e) {
      if (inCinema()) return;               // the cinema owns space and the arrow keys
      if (e.target !== fig && e.target.closest && e.target.closest("button, a, input, select")) return;
      if (e.key === "ArrowRight" || e.key === "Enter" || e.key === " ") { e.preventDefault(); show(current + 1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); show(current - 1); }
    });
    node.__scene = {
      el: node,
      count: scene.steps.length,
      go: show,
      relabel: function () {       // the button and the hint are the only scene strings built from t()
        next.textContent = t("next");
        syncReadBtn();
        capDetail.textContent = scene.steps[current].detail || (current === 0 ? t("sceneHint") : "");
      },
      text: function (i) {
        var st = scene.steps[i] || {};
        return { title: st.title || "", detail: st.detail || "" };
      }
    };
    syncReadBtn();
    show(0);
  }


  /* ---- <ex-chart> : a baked Vega-Lite chart ---------------------------------- */
  function renderChart(node) {
    if (node.__ex) return;
    node.__ex = true;
    var m = mediaFor(node);
    if (!m || m.kind !== "chart") { mediaMissing(node); renderBadge(node); return; }
    var fig = el("figure", "ex-chart");
    var body = el("div", "ex-chart-body");
    fig.appendChild(body);
    var caption = node.getAttribute("caption");
    if (caption) fig.appendChild(el("figcaption", "ex-cap", caption));
    node.appendChild(fig);
    renderBadge(node);
    node.__chart = { body: body, manifest: m, view: null, host: null, tip: null };
    paintChart(node);
  }

  function paintChart(node, forceStatic) {
    var st = node.__chart, m = st.manifest;
    st.body.textContent = "";
    ["light", "dark"].forEach(function (theme) {
      var box = el("div", "ex-chart-svg ex-chart-" + theme);
      var picture = document.createElement("img");
      picture.alt = node.getAttribute("caption") || "";
      picture.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent((m.svg && m.svg[theme]) || "");
      box.appendChild(picture);       // SVG stays in an inert image document, never parsed into the card DOM
      st.body.appendChild(box);
    });
    if (!forceStatic && node.hasAttribute("interactive") && m.vega && window.vega && window.vegaInterpreter) mountChart(node);
  }

  function mountChart(node) {
    var st = node.__chart, m = st.manifest, vega = window.vega;
    var theme = currentTheme();
    var spec = m.vega[theme] || m.vega.light || m.vega.dark;
    if (!spec) return;
    spec = Object.assign({}, spec, {
      background: "transparent",
      autosize: { type: "fit", contains: "padding", resize: true }
    });
    st.body.textContent = "";
    var host = el("div", "ex-chart-canvas");
    st.body.appendChild(host);
    var tip = el("div", "ex-tip");
    tip.hidden = true;
    st.body.appendChild(tip);            // not inside the Vega container: a render replaces its children
    try {
      var runtime = vega.parse(spec, null, { ast: true });
      st.view = new vega.View(runtime, {
        renderer: "svg", container: host, hover: true, expr: window.vegaInterpreter
      });
    } catch (e) {
      st.body.textContent = "";
      paintChart(node, true);
      return;
    }
    st.host = host;
    st.tip = tip;
    var fields = (m.tooltip || []).slice();
    // Vega calls this as (handler, event, item, value); `value` is what the spec's tooltip encoding asked for.
    st.view.tooltip(function (handler, event, item, value) {
      if (!item || item.exit || !item.datum) { tip.hidden = true; return; }
      var datum = value && typeof value === "object" ? value : item.datum;
      var keys = fields.filter(function (k) { return datum[k] !== undefined; });
      if (!keys.length) {
        keys = Object.keys(datum).filter(function (k) {
          return k.charAt(0) !== "_" && datum[k] !== null && datum[k] !== undefined;
        }).slice(0, 6);
      }
      tip.textContent = "";
      keys.forEach(function (k) {
        var row = el("div", "ex-tip-row");
        row.appendChild(el("b", null, k));
        row.appendChild(el("span", null, String(datum[k])));
        tip.appendChild(row);
      });
      if (!tip.childNodes.length) { tip.hidden = true; return; }
      var box = st.body.getBoundingClientRect();
      tip.hidden = false;
      var x = (event.clientX || 0) - box.left, y = (event.clientY || 0) - box.top;
      tip.style.left = Math.max(0, Math.min(box.width - tip.offsetWidth - 4, x + 12)) + "px";
      tip.style.top = Math.max(0, Math.min(box.height - tip.offsetHeight - 4, y + 12)) + "px";
    });
    host.addEventListener("mouseleave", function () { tip.hidden = true; });
    st.view.runAsync().catch(function () {
      try { st.view.finalize(); } catch (e) { /* already gone */ }
      st.view = null;
      st.tip = null;
      paintChart(node, true);                // a spec Vega cannot draw still has its baked SVG
    });
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(function () {
        if (st.view) st.view.resize().runAsync();
      }).observe(host);
    }
  }

  function refreshCharts() {
    document.querySelectorAll("ex-chart").forEach(function (node) {
      var st = node.__chart;
      if (!st || !st.view) return;          // static charts swap their baked SVGs with CSS alone
      try { st.view.finalize(); } catch (e) { /* already gone */ }
      st.view = null;
      st.tip = null;
      paintChart(node);
    });
  }


  /* ---- screening: play the card frame by frame, reading each caption aloud ----
   * A stepper's radio frames and an <ex-scene>'s steps are both playable. The card speaks the caption with the
   * browser's speech synthesis, waits for the sentence to end, then moves to the next frame. When the browser has
   * no voice (or refuses to speak), a reading-pace timer keeps the screening running instead of stalling. */
  var cinema = null;
  var speech = typeof window.speechSynthesis !== "undefined" ? window.speechSynthesis : null;
  var inlineSpeech = { on: false, speaking: false, token: 0, audio: null, frames: null, syncBtn: null };

  function stopInlineAudio() {
    inlineSpeech.token++;
    inlineSpeech.speaking = false;
    if (inlineSpeech.audio) {
      var a = inlineSpeech.audio;
      inlineSpeech.audio = null;
      try { a.onended = null; a.onerror = null; a.pause(); a.removeAttribute("src"); a.load(); } catch (e) {}
    }
    if (speech && !cinema) {
      try { if (speech.speaking || speech.pending || speech.paused) { speech.cancel(); speech.resume(); } } catch (e) {}
    }
    if (inlineSpeech.syncBtn) inlineSpeech.syncBtn();
  }

  function stopInlineSpeech() {
    inlineSpeech.on = false;
    stopInlineAudio();
  }

  function speakInlineFrame(frames, idx) {
    if (!inlineSpeech.on || cinema || !frames) return;
    stopInlineAudio();
    var token = ++inlineSpeech.token;
    var text = frames.text(idx);
    var sentence = clean([text && text.title, text && text.detail].filter(Boolean).join("。"));
    if (!sentence) return;
    function finish() {
      if (inlineSpeech.token !== token) return;
      inlineSpeech.speaking = false;
      if (inlineSpeech.syncBtn) inlineSpeech.syncBtn();
    }
    var n = narrationFor();
    var track = n && n.frames ? n.frames[idx] : null;
    var live = cinemaVoice || voiceFor(root.getAttribute("lang"));
    if (track && track.audio && !(live && isNatural(live))) {
      var a = new Audio(track.audio);
      inlineSpeech.audio = a;
      a.onplay = function () { if (inlineSpeech.token === token) { inlineSpeech.speaking = true; if (inlineSpeech.syncBtn) inlineSpeech.syncBtn(); } };
      a.onended = finish;
      a.onerror = finish;
      var p = a.play();
      if (p && typeof p.catch === "function") p.catch(finish);
      return;
    }
    if (!speech) return;
    var u = new window.SpeechSynthesisUtterance(sentence);
    u.lang = root.getAttribute("lang") || "zh-CN";
    if (live) { u.voice = live; cinemaVoice = live; }
    u.rate = 1;
    u.pitch = 1;
    u.onstart = function () { if (inlineSpeech.token === token) { inlineSpeech.speaking = true; if (inlineSpeech.syncBtn) inlineSpeech.syncBtn(); } };
    u.onend = finish;
    u.onerror = finish;
    try {
      speech.resume();
      if (speech.speaking || speech.pending) speech.cancel();
      speech.speak(u);
    } catch (e) { finish(); }
  }

  function clampIndex(i, n) { return Math.max(0, Math.min(n - 1, i)); }
  function clean(s) { return (s || "").replace(/\s+/g, " ").trim(); }

  function isNatural(v) { return /Online \(Natural\)|Natural/i.test(v.name || ""); }
  function voiceKey(v) { return (v.name || "") + "|" + (v.lang || ""); }
  function voiceLabel(v) {
    var n = (v.name || "").replace(/^Microsoft\s+/, "").replace(/\s+Online \(Natural\).*$/, "").replace(/\s+-\s+.*$/, "");
    return n + (isNatural(v) ? "（自然）" : "（本地）");
  }
  function langVoices(lang) {
    var all = speech ? speech.getVoices() || [] : [];
    var zh = (lang || "").toLowerCase().indexOf("zh") === 0;
    var prefix = zh ? "zh" : "en";
    var same = all.filter(function (v) { return (v.lang || "").toLowerCase().indexOf(prefix) === 0; });
    return same.length ? same : all;
  }
  function voiceFor(lang) {
    if (!speech) return null;
    var same = langVoices(lang);
    if (!same.length) return null;
    var zh = (lang || "").toLowerCase().indexOf("zh") === 0;
    var natural = same.filter(isNatural);
    var exact = natural.filter(function (v) { return (v.lang || "").toLowerCase() === (zh ? "zh-cn" : "en-us"); });
    var pool = exact.length ? exact : natural.filter(function (v) { return /^zh-cn|^en-us/i.test(v.lang || ""); });
    if (!pool.length) pool = natural;
    var prefer = zh
      ? ["晓晓", "云希", "云健", "晓伊", "云扬", "云夏", "Xiaoxiao", "Yunxi", "Yunjian", "Xiaoyi", "Yunyang", "Yunxia"]
      : ["Aria", "Jenny", "Guy", "Emma", "Brian", "Ava", "Andrew", "Natural", "Google"];
    for (var p = 0; p < prefer.length; p++) {
      for (var i = 0; i < pool.length; i++) if ((pool[i].name || "").indexOf(prefer[p]) >= 0) return pool[i];
    }
    if (pool.length) return pool[0];
    var local = same.filter(function (v) { return v.localService && (!zh || /^zh-cn/i.test(v.lang || "")); });
    return local[0] || same[0];
  }
  function voiceOptions(lang) {
    var all = langVoices(lang), seen = {}, out = [];
    all.forEach(function (v) {
      var k = voiceKey(v);
      if (!seen[k]) { seen[k] = 1; out.push(v); }
    });
    out.sort(function (a, b) {
      var an = isNatural(a) ? 0 : 1, bn = isNatural(b) ? 0 : 1;
      if (an !== bn) return an - bn;
      return (a.lang || "").localeCompare(b.lang || "");
    });
    return out;
  }
  function whenVoices(cb) {
    if (!speech) return cb();
    if ((speech.getVoices() || []).length) return cb();
    var done = false;
    function fire() {
      if (done) return;
      done = true;
      try { speech.removeEventListener("voiceschanged", fire); } catch (e) { /* older engine */ }
      cb();
    }
    try { speech.addEventListener("voiceschanged", fire); } catch (e) { /* older engine */ }
    window.setTimeout(fire, 1500);
  }
  var cinemaVoice = voiceFor(root.getAttribute("lang"));
  if (speech && typeof speech.addEventListener === "function") {
    speech.addEventListener("voiceschanged", function () { if (!cinemaVoice) cinemaVoice = voiceFor(root.getAttribute("lang")); });
  }

  function stepperFrames() {
    var figs = document.querySelectorAll("figure.stepper");
    for (var f = 0; f < figs.length; f++) {
      var radios = figs[f].querySelectorAll('input.st[type="radio"]');
      if (radios.length < 2) continue;
      var caps = figs[f].querySelectorAll(".caps .cap");
      if (!caps.length) caps = figs[f].querySelectorAll(".cap");
      var fig = figs[f];
      return {
        el: fig,
        count: radios.length,
        go: function (i) {
          var r = radios[clampIndex(i, radios.length)];
          if (r && !r.checked) { r.checked = true; r.dispatchEvent(new Event("change", { bubbles: true })); }
        },
        text: function (i) {
          var cap = caps[i];
          if (!cap) return { title: "", detail: "" };
          var b = cap.querySelector("b"), s = cap.querySelector("span");
          return { title: clean(b ? b.textContent : cap.textContent), detail: clean(s ? s.textContent : "") };
        }
      };
    }
    return null;
  }

  function sceneFrames() {
    var nodes = document.querySelectorAll("ex-scene");
    for (var i = 0; i < nodes.length; i++) if (nodes[i].__scene && nodes[i].__scene.count > 1) return nodes[i].__scene;
    return null;
  }

  /* A card may ship media/narration.json: one pre-recorded clip per frame. When it does, the screening plays
   * those clips instead of the device's voices; the browser's speechSynthesis remains the fallback. */
  var narration = null;
  function narrationFor() {
    if (narration !== null) return narration;
    narration = false;
    var box = document.getElementById("atlas-media-registry");
    if (!box) return narration;
    try {
      var reg = JSON.parse(box.textContent || "{}") || {};
      var n = reg.narration;
      if (n && n.kind === "narration" && n.frames && n.frames.length) narration = n;
    } catch (e) { /* no registry, no narration */ }
    return narration;
  }
  function voiceName(v) {
    return v ? v.replace(/^zh-CN-/, "").replace(/Neural$/, "") : "";
  }

  function cinemaUi(frames, title) {
    var rootEl = el("div", "ex-cinema");
    rootEl.setAttribute("role", "dialog");
    rootEl.setAttribute("aria-modal", "true");
    rootEl.setAttribute("aria-label", title);
    var shell = el("div", "ex-cinema-shell");
    var head = el("header", "ex-cinema-head");
    var h = el("h2", "ex-cinema-title", title);
    var layoutBtn = el("button", "ex-cinema-layout", t("layoutSide"));
    layoutBtn.type = "button";
    layoutBtn.title = t("layoutHint");
    var count = el("div", "ex-cinema-count");
    count.setAttribute("aria-live", "off");
    var exit = el("button", "ex-cinema-exit", "×");
    exit.type = "button";
    exit.setAttribute("aria-label", t("exitCinema"));
    head.appendChild(el("div", "ex-cinema-kicker", t("cinema")));
    head.appendChild(h);
    head.appendChild(layoutBtn);
    head.appendChild(count);
    head.appendChild(exit);

    var body = el("div", "ex-cinema-body");
    var main = el("div", "ex-cinema-main");
    var stage = el("div", "ex-cinema-stage");
    main.appendChild(stage);

    var aside = el("aside", "ex-cinema-aside");
    var stepsEl = el("div", "ex-cinema-steps");
    var stepBtns = [];
    for (var si = 0; si < frames.count; si++) {
      var sb = el("button", "ex-cinema-step", String(si + 1));
      sb.type = "button";
      var stxt = frames.text(si);
      sb.title = (stxt && stxt.title) || (t("frame") + " " + (si + 1));
      sb.setAttribute("aria-label", (si + 1) + ". " + sb.title);
      stepBtns.push(sb);
      stepsEl.appendChild(sb);
    }

    var cap = el("div", "ex-cinema-caption");
    cap.setAttribute("aria-live", "polite");
    var capB = el("b"), capS = el("span");
    cap.appendChild(capB);
    cap.appendChild(capS);

    var bar = el("footer", "ex-cinema-bar");
    var track = el("div", "ex-cinema-track");
    var fill = el("i");
    track.appendChild(fill);
    var controls = el("div", "ex-cinema-controls");
    var prev = el("button", "ex-cinema-prev", "←");
    prev.type = "button";
    prev.setAttribute("aria-label", t("prev"));
    prev.title = t("prev");
    var toggle = el("button", "ex-cinema-toggle");
    toggle.type = "button";
    var next = el("button", "ex-cinema-next", "→");
    next.type = "button";
    next.setAttribute("aria-label", t("next"));
    next.title = t("next");
    controls.appendChild(prev);
    controls.appendChild(toggle);
    controls.appendChild(next);

    var epNav = el("div", "ex-cinema-ep-nav");
    epNav.style.display = "none";
    var prevEp = el("button", "ex-cinema-ep-btn ex-cinema-ep-prev", "⏮ " + t("prevEp"));
    prevEp.type = "button";
    var epCount = el("span", "ex-cinema-ep-count");
    var nextEp = el("button", "ex-cinema-ep-btn ex-cinema-ep-next", t("nextEp") + " ⏭");
    nextEp.type = "button";
    epNav.appendChild(prevEp);
    epNav.appendChild(epCount);
    epNav.appendChild(nextEp);

    var meta = el("div", "ex-cinema-meta");
    var voice = el("select", "ex-cinema-voice");
    voice.setAttribute("aria-label", t("voice"));
    voice.title = t("voice");
    var status = el("div", "ex-cinema-status");
    status.setAttribute("aria-live", "polite");
    var retry = el("button", "ex-cinema-retry", t("retryVoice"));
    retry.type = "button";
    retry.style.display = "none";
    meta.appendChild(voice);
    meta.appendChild(status);
    meta.appendChild(retry);

    bar.appendChild(track);
    bar.appendChild(controls);
    bar.appendChild(epNav);
    bar.appendChild(meta);

    aside.appendChild(stepsEl);
    aside.appendChild(cap);
    aside.appendChild(bar);
    body.appendChild(main);
    body.appendChild(aside);

    shell.appendChild(head);
    shell.appendChild(body);
    rootEl.appendChild(shell);
    return { root: rootEl, stage: stage, layoutBtn: layoutBtn, count: count, exit: exit, stepBtns: stepBtns,
             cap: cap, capB: capB, capS: capS, prev: prev, toggle: toggle, next: next,
             epNav: epNav, prevEp: prevEp, epCount: epCount, nextEp: nextEp,
             voice: voice, fill: fill, status: status, retry: retry };
  }

  function updateCinemaNav() {
    if (!cinema || !cinema.ui || !cinema.ui.epNav) return;
    var ui = cinema.ui;
    if (!hostNav || hostNav.total < 2) { ui.epNav.style.display = "none"; return; }
    ui.epNav.style.display = "";
    ui.prevEp.textContent = "⏮ " + t("prevEp");
    ui.nextEp.textContent = t("nextEp") + " ⏭";
    ui.prevEp.disabled = !hostNav.prev;
    ui.prevEp.title = hostNav.prev ? hostNav.prev.title : "";
    ui.nextEp.disabled = !hostNav.next;
    ui.nextEp.title = hostNav.next ? hostNav.next.title : "";
    ui.nextEp.classList.toggle("is-highlight", !!(cinema.finished && hostNav.next));
    ui.epCount.textContent = (hostNav.index + 1) + " / " + hostNav.total + " " + t("epUnit");
  }

  function applyCinemaLayout() {
    if (!cinema) return;
    var vw = window.innerWidth || 1280, vh = window.innerHeight || 720;
    var mode = cinema.layoutMode;
    if (!mode) {
      if (vw < 960 || vw < vh * 1.05) {
        mode = "stack";
      } else {
        var svg = cinema.ui.stage.querySelector("svg");
        var vb = svg && svg.viewBox && svg.viewBox.baseVal;
        var sw = (vb && vb.width) || 960, sh = (vb && vb.height) || 640;
        var sidePanel = Math.max(340, Math.min(460, vw * 0.28));
        var sSide = Math.min(Math.max(200, vw - sidePanel - 96) / sw, Math.max(200, vh - 108) / sh);
        var sStack = Math.min(Math.max(200, vw - 72) / sw, Math.max(160, vh - 270) / sh);
        mode = sSide >= sStack * 0.88 ? "side" : "stack";
      }
    }
    var isStack = mode === "stack";
    cinema.ui.root.classList.toggle("is-stack", isStack);
    cinema.ui.layoutBtn.textContent = isStack ? t("layoutStack") : t("layoutSide");
  }

  function fillVoiceSelect(select, chosen) {
    if (!select) return;
    var opts = voiceOptions(root.getAttribute("lang"));
    var natural = opts.filter(isNatural);
    select.textContent = "";
    if (narrationFor() && !natural.length) { select.style.display = "none"; return; }
    if (opts.length < 2) { select.style.display = "none"; return; }
    select.style.display = "";
    opts.forEach(function (v) {
      var o = document.createElement("option");
      o.value = voiceKey(v);
      o.textContent = voiceLabel(v);
      if (chosen && voiceKey(chosen) === o.value) o.selected = true;
      select.appendChild(o);
    });
  }

  function enterCinema(frames, fromHost) {
    if (cinema) return;
    stopInlineSpeech();
    var fig = frames.el;
    var placeholder = document.createComment("atlas-cinema");
    fig.parentNode.insertBefore(placeholder, fig);
    var titleEl = document.querySelector("h1");
    var title = clean(titleEl ? titleEl.textContent : document.title) || document.title || t("cinema");
    var ui = cinemaUi(frames, title);
    fig.classList.add("ex-cinema-figure");
    ui.stage.appendChild(fig);
    document.body.appendChild(ui.root);
    document.body.classList.add("ex-cinema-on");
    root.style.setProperty("--ex-scale", "1");
    var onResize = function () { applyCinemaLayout(); };
    cinema = { frames: frames, fig: fig, placeholder: placeholder, ui: ui, layoutMode: null, onResize: onResize,
               index: 0, playing: false, finished: false, token: 0,
               timer: 0, watch: 0, broken: false, liveFailures: 0, speechDelay: 0, voice: cinemaVoice, live: false, audio: null };
    window.addEventListener("resize", onResize);
    applyCinemaLayout();
    ui.layoutBtn.addEventListener("click", function () {
      if (!cinema) return;
      cinema.layoutMode = cinema.ui.root.classList.contains("is-stack") ? "side" : "stack";
      applyCinemaLayout();
    });
    ui.stepBtns.forEach(function (btn, idx) {
      btn.addEventListener("click", function () {
        if (!cinema) return;
        cinema.finished = false;
        cinema.broken = false;
        cinema.liveFailures = 0;
        cinema.ui.retry.style.display = "none";
        showFrame(idx);
        if (!cinema.playing) updateToggle();
      });
    });
    ui.exit.addEventListener("click", exitCinema);
    ui.toggle.addEventListener("click", function () { if (cinema) { if (cinema.playing) pauseCinema(); else playCinema(); } });
    ui.prev.addEventListener("click", function () { jumpCinema(-1); });
    ui.next.addEventListener("click", function () { jumpCinema(1); });
    ui.prevEp.addEventListener("click", function () {
      if (hostNav && hostNav.prev) { stopSpeech(); stopInlineSpeech(); post({ type: "atlas:nav-card", id: hostNav.prev.id }); }
    });
    ui.nextEp.addEventListener("click", function () {
      if (hostNav && hostNav.next) { stopSpeech(); stopInlineSpeech(); post({ type: "atlas:nav-card", id: hostNav.next.id }); }
    });
    ui.retry.addEventListener("click", retryVoice);
    ui.voice.addEventListener("change", function () {
      if (!cinema) return;
      var opts = voiceOptions(root.getAttribute("lang"));
      var picked = null;
      for (var i = 0; i < opts.length; i++) {
        if (voiceKey(opts[i]) === ui.voice.value) picked = opts[i];
      }
      if (!picked) return;
      cinema.voice = picked;
      cinemaVoice = picked;
      cinema.live = true;
      cinema.broken = false;
      cinema.liveFailures = 0;
      cinema.ui.retry.style.display = "none";
      if (cinema.playing) speakFrame(cinema.index);
    });
    ui.stage.addEventListener("click", function (e) {
      if (e.target && e.target.closest && e.target.closest("button")) return;
      if (cinema) { if (cinema.playing) pauseCinema(); else playCinema(); }
    });
    showFrame(0);
    updateToggle();
    updateCinemaNav();
    ui.status.textContent = t("cinemaHint");
    fillVoiceSelect(ui.voice, cinema.voice);
    if (!fromHost) post({ type: "atlas:cinema", action: "enter" });
    whenVoices(function () {
      if (!cinema) return;
      if (!cinema.voice) cinema.voice = voiceFor(root.getAttribute("lang"));
      fillVoiceSelect(ui.voice, cinema.voice);
      window.setTimeout(function () { if (cinema && !cinema.playing) playCinema(); }, 120);
    });
  }

  function exitCinema() {
    if (!cinema) return;
    var c = cinema;
    stopSpeech();
    if (c.onResize) window.removeEventListener("resize", c.onResize);
    c.fig.classList.remove("ex-cinema-figure");
    if (c.placeholder.parentNode) c.placeholder.parentNode.replaceChild(c.fig, c.placeholder);
    if (c.ui.root.parentNode) c.ui.root.parentNode.removeChild(c.ui.root);
    document.body.classList.remove("ex-cinema-on");
    if (normalScale) root.style.setProperty("--ex-scale", normalScale);
    else root.style.removeProperty("--ex-scale");
    cinema = null;
    if (legacyRecalc) legacyRecalc();
    post({ type: "atlas:cinema", action: "exit" });
  }

  function updateToggle() {
    if (!cinema) return;
    var label = cinema.playing ? "❚❚ " + t("pause")
      : cinema.finished ? "↻ " + t("replay")
      : cinema.index > 0 ? "▶ " + t("resume") : "▶ " + t("play");
    cinema.ui.toggle.textContent = label;
    cinema.ui.toggle.setAttribute("aria-pressed", cinema.playing ? "true" : "false");
  }

  function showFrame(i) {
    if (!cinema) return;
    var f = cinema.frames, n = f.count;
    cinema.index = clampIndex(i, n);
    f.go(cinema.index);
    var text = f.text(cinema.index);
    cinema.ui.capB.textContent = text.title;
    cinema.ui.capS.textContent = text.detail;
    cinema.ui.capB.style.display = text.title ? "" : "none";
    cinema.ui.capS.style.display = text.detail ? "" : "none";
    if (cinema.ui.cap) cinema.ui.cap.scrollTop = 0;
    cinema.ui.count.textContent = (cinema.index + 1) + " / " + n;
    cinema.ui.fill.style.width = ((cinema.index + 1) / n * 100).toFixed(2) + "%";
    cinema.ui.prev.disabled = cinema.index === 0;
    cinema.ui.next.disabled = cinema.index === n - 1;
    cinema.ui.stepBtns.forEach(function (b, idx) {
      b.className = "ex-cinema-step" + (idx === cinema.index ? " is-on" : idx < cinema.index ? " is-done" : "");
      b.setAttribute("aria-current", idx === cinema.index ? "true" : "false");
    });
    if (cinema.playing) speakFrame(cinema.index);
  }

  function playCinema() {
    if (!cinema) return;
    if (cinema.finished) { cinema.finished = false; cinema.index = 0; }
    cinema.playing = true;
    cinema.broken = false;
    cinema.liveFailures = 0;
    cinema.speechDelay = 250;
    cinema.ui.retry.style.display = "none";
    updateToggle();
    updateCinemaNav();
    showFrame(cinema.index);
  }

  function retryVoice() {
    if (!cinema) return;
    cinema.broken = false;
    cinema.liveFailures = 0;
    cinema.ui.retry.style.display = "none";
    if (!cinema.playing) { playCinema(); return; }
    cinema.speechDelay = 350;
    speakFrame(cinema.index);
  }

  function pauseCinema() {
    if (!cinema) return;
    cinema.playing = false;
    stopSpeech();
    updateToggle();
    cinema.ui.retry.style.display = "none";
    cinema.ui.status.textContent = t("paused");
  }

  function finishCinema() {
    if (!cinema) return;
    cinema.playing = false;
    cinema.finished = true;
    stopSpeech();
    updateToggle();
    updateCinemaNav();
    cinema.ui.retry.style.display = "none";
    cinema.ui.status.textContent = t("ended");
  }

  function jumpCinema(d) {
    if (!cinema) return;
    var i = cinema.index + d;
    if (i < 0 || i >= cinema.frames.count) return;
    cinema.finished = false;
    cinema.broken = false;
    cinema.liveFailures = 0;
    cinema.ui.retry.style.display = "none";
    showFrame(i);
    updateCinemaNav();
    if (!cinema.playing) updateToggle();
  }

  function stopSpeech() {
    if (!cinema) return;
    cinema.token++;
    window.clearTimeout(cinema.timer);
    window.clearTimeout(cinema.watch);
    cinema.timer = 0;
    cinema.watch = 0;
    if (cinema.audio) {
      var a = cinema.audio;
      cinema.audio = null;
      try {
        a.onended = null;
        a.onerror = null;
        a.pause();
        a.removeAttribute("src");
        a.load();
      } catch (e) { /* already gone */ }
    }
    if (speech) {
      try {
        if (speech.speaking || speech.pending || speech.paused) {
          speech.cancel();
          speech.resume();
        }
      } catch (e) { /* no synth after all */ }
    }
  }

  function scheduleNext(token) {
    if (!cinema || cinema.token !== token || !cinema.playing) return;
    window.clearTimeout(cinema.timer);
    cinema.timer = window.setTimeout(function () {
      if (!cinema || cinema.token !== token || !cinema.playing) return;
      if (cinema.index + 1 >= cinema.frames.count) finishCinema();
      else showFrame(cinema.index + 1);
    }, 420);
  }

  function fallbackSpeech(token, sentence) {
    if (!cinema || cinema.token !== token) return;
    window.clearTimeout(cinema.watch);
    var chars = sentence.replace(/\s+/g, "").length;
    var ms = Math.max(2400, Math.min(20000, chars * 210));
    cinema.broken = true;
    cinema.ui.status.textContent = speech ? t("ttsFallback") : t("ttsBlocked");
    if (cinema.ui.retry) cinema.ui.retry.style.display = speech ? "" : "none";
    window.clearTimeout(cinema.timer);
    cinema.timer = window.setTimeout(function () {
      if (cinema && cinema.playing && cinema.token === token) scheduleNext(token);
    }, ms);
  }

  function speakFrame(i) {
    if (!cinema || !cinema.playing) return;
    stopSpeech();
    var token = ++cinema.token;
    var text = cinema.frames.text(i);
    var sentence = clean([text.title, text.detail].filter(Boolean).join("。"));
    cinema.ui.status.textContent = "";
    if (cinema.ui.retry) cinema.ui.retry.style.display = "none";
    if (!sentence) {
      cinema.timer = window.setTimeout(function () { if (cinema && cinema.playing && cinema.token === token) scheduleNext(token); }, 1400);
      return;
    }
    var live = cinema.voice || voiceFor(root.getAttribute("lang"));
    if (live && (cinema.live || isNatural(live)) && !cinema.broken) { speakWithVoice(token, sentence); return; }
    var n = narrationFor();
    var track = n && n.frames ? n.frames[i] : null;
    if (track && track.audio) { playNarration(token, track, sentence); return; }
    if (!speech || cinema.broken) { fallbackSpeech(token, sentence); return; }
    speakWithVoice(token, sentence);
  }

  function playNarration(token, track, sentence) {
    if (!cinema || cinema.token !== token) return;
    var a = new Audio(track.audio);
    cinema.audio = a;
    a.preload = "auto";
    var failed = false;
    function fail() {
      if (failed || !cinema || cinema.token !== token) return;
      failed = true;
      if (cinema.audio === a) cinema.audio = null;
      try { a.onended = null; a.onerror = null; a.pause(); a.removeAttribute("src"); a.load(); } catch (e) { /* gone */ }
      if (speech && !cinema.broken) speakWithVoice(token, sentence);
      else fallbackSpeech(token, sentence);
    }
    var n = narrationFor();
    a.onplay = function () {
      if (!cinema || cinema.token !== token) return;
      var who = n && n.voice ? voiceName(n.voice) : "";
      cinema.ui.retry.style.display = "none";
      cinema.ui.status.textContent = t("reading") + (who ? " · " + who : "");
    };
    a.onended = function () {
      if (!cinema || cinema.token !== token) return;
      window.clearTimeout(cinema.watch);
      cinema.ui.status.textContent = "";
      scheduleNext(token);
    };
    a.onerror = function () { fail(); };
    var p = a.play();
    if (p && typeof p.catch === "function") p.catch(function () { fail(); });
    window.clearTimeout(cinema.watch);
    cinema.watch = window.setTimeout(function () {
      if (cinema && cinema.playing && cinema.token === token) fail();
    }, Math.max(10000, sentence.length * 350 + 8000));
  }

  function afterSpeechFailure(token, sentence) {
    if (!cinema || cinema.token !== token) return;
    cinema.ui.retry.style.display = "none";
    var n = narrationFor();
    var track = n && n.frames ? n.frames[cinema.index] : null;
    if (track && track.audio) { playNarration(token, track, sentence); return; }
    fallbackSpeech(token, sentence);
  }

  function speakWithVoice(token, sentence, attempt) {
    if (!cinema || cinema.token !== token) return;
    attempt = attempt || 0;
    var u = new window.SpeechSynthesisUtterance(sentence);
    u.lang = root.getAttribute("lang") || "zh-CN";
    var v = cinema.voice || voiceFor(u.lang);
    if (v) { u.voice = v; cinema.voice = v; }
    u.rate = 1;
    u.pitch = 1;
    var started = false, ended = false;
    function finishOnce() { if (ended) return false; ended = true; return true; }
    function retry() {
      if (!cinema || cinema.token !== token || !cinema.playing) return;
      window.clearTimeout(cinema.watch);
      if (attempt < 1) {
        try { speech.cancel(); speech.resume(); } catch (e) { /* gone */ }
        cinema.ui.status.textContent = t("connecting");
        window.setTimeout(function () {
          if (!cinema || cinema.token !== token || !cinema.playing) return;
          speakWithVoice(token, sentence, 1);
        }, 400);
        return;
      }
      cinema.broken = true;
      cinema.liveFailures = (cinema.liveFailures || 0) + 1;
      afterSpeechFailure(token, sentence);
    }
    u.onstart = function () {
      if (!cinema || cinema.token !== token || ended) return;
      started = true;
      if (cinema.ui.retry) cinema.ui.retry.style.display = "none";
      cinema.ui.status.textContent = t("reading") + (u.voice ? " · " + u.voice.name : "");
      window.clearTimeout(cinema.watch);
      cinema.watch = window.setTimeout(function () {
        if (!cinema || cinema.token !== token || !cinema.playing) return;
        if (finishOnce()) retry();
      }, 25000 + sentence.length * 200);
    };
    u.onend = function () {
      if (!cinema || cinema.token !== token || !finishOnce()) return;
      window.clearTimeout(cinema.watch);
      cinema.ui.status.textContent = "";
      scheduleNext(token);
    };
    u.onerror = function () {
      // Our own cancels bump cinema.token first, so reaching this point with the current token means the engine was
      // interrupted or cancelled by something else: retry instead of leaving the screening with no timer running.
      if (!cinema || cinema.token !== token || !finishOnce()) return;
      window.clearTimeout(cinema.watch);
      retry();
    };
    window.clearTimeout(cinema.watch);
    cinema.watch = window.setTimeout(function () {
      if (!cinema || cinema.token !== token || !cinema.playing) return;
      if (!started && finishOnce()) retry();
    }, 8000);
    if (attempt) cinema.ui.status.textContent = t("connecting");
    var delay = attempt ? 0 : (cinema.speechDelay || 140);
    cinema.speechDelay = 0;
    window.setTimeout(function () {
      if (!cinema || cinema.token !== token || ended) return;
      try {
        speech.resume();
        if (speech.speaking || speech.pending) speech.cancel();
        speech.speak(u);
      } catch (e) {
        if (finishOnce()) retry();
      }
    }, delay);
  }

  function installLegacy() {
    if (sceneFrames()) return;
    var stepper = document.querySelector("figure.stepper");
    if (!stepper) return;
    var paper = stepper.parentElement;
    if (!paper) return;
    var node = paper;
    while (node && node !== document.body) {
      if (node.matches && node.matches(".ex, .wrap, .card, main, article")) paper = node;
      node = node.parentElement;
    }
    legacy = true;
    document.body.classList.add("ex-legacy");
    document.body.style.maxWidth = "none";
    paper.classList.add("ex-legacy-paper");
    function recalc() {
      if (!legacy || cinema || !paper) return;
      paper.style.zoom = "";
      var w = window.innerWidth;
      var design = paper.getBoundingClientRect().width;
      if (!design || design < 100) return;
      var z = Math.max(0.75, Math.min(2.6, w / design));
      paper.style.zoom = String(Math.round(z * 1000) / 1000);
    }
    legacyRecalc = recalc;
    window.addEventListener("resize", recalc);
    recalc();
  }

  function installCinema() {
    var frames = stepperFrames() || sceneFrames();
    if (!frames || frames.count < 2) return;
    var bar = el("div", "ex-cinema-launchbar");
    var btn = el("button", "ex-cinema-launch");
    btn.type = "button";
    btn.title = t("cinemaHint");
    btn.setAttribute("aria-label", t("cinema") + " — " + t("cinemaHint"));
    btn.appendChild(el("span", "ex-cinema-launch-icon", "▶"));
    btn.appendChild(el("span", null, t("cinema")));
    btn.addEventListener("click", function () {
      var f = stepperFrames() || sceneFrames();
      if (f) enterCinema(f);
    });
    bar.appendChild(btn);
    document.body.insertBefore(bar, document.body.firstChild);
    post({ type: "atlas:playback", available: true, frames: frames.count });
  }

  document.addEventListener("keydown", function (e) {
    if (!cinema) return;
    var tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    if (e.key === "Escape") { e.preventDefault(); exitCinema(); }
    else if (e.key === " " || e.key === "Spacebar") {
      e.preventDefault();
      if (cinema.playing) pauseCinema(); else playCinema();
    } else if (e.key === "ArrowRight") { e.preventDefault(); jumpCinema(1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); jumpCinema(-1); }
  });

  // The viewer is a different document, so key events inside the card never reach its Escape handler. Outside
  // cinema mode the card is not using Escape itself, so forward it; in cinema mode the listener above exits instead.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !document.body.classList.contains("ex-cinema-on")) post({ type: "atlas:close" });
  }, true);

  function cleanupAudio() { stopSpeech(); stopInlineSpeech(); }
  window.addEventListener("pagehide", cleanupAudio);
  window.addEventListener("beforeunload", cleanupAudio);


  function init() {
    document.querySelectorAll("ex-table").forEach(renderTable);
    document.querySelectorAll("ex-stage").forEach(renderStage);
    document.querySelectorAll("ex-compare").forEach(renderCompare);
    document.querySelectorAll("ex-anim").forEach(renderAnim);
    document.querySelectorAll("ex-scene").forEach(renderScene);
    document.querySelectorAll("ex-chart").forEach(renderChart);
    installLegacy();
    installCinema();
    document.addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("a[href]");
      if (!a) return;
      var href = a.getAttribute("href");
      if (href.indexOf("atlas://") === 0) {
        e.preventDefault();
        post({ type: "atlas:open", target: decodeURIComponent(href.slice("atlas://".length)) });
      } else if (href.charAt(0) !== "#") {
        e.preventDefault();             // nothing else may navigate inside the sandbox
      }
    });
    if (typeof ResizeObserver === "function") {
      var last = 0;
      new ResizeObserver(function () {
        var h = Math.ceil(document.documentElement.getBoundingClientRect().height);
        if (h !== last) { last = h; post({ type: "atlas:height", height: h }); }
      }).observe(document.documentElement);
    }
    post({ type: "atlas:ready", kit: KIT });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
