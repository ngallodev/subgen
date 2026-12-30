// Shared pieces: DOM helper, router, search, theme toggle and the audience switch. Every piece of text reaches the
// page through textContent or createTextNode; nothing here builds HTML from strings.
//
// Audience: "user" (End user, the default) draws only model.user, the plain-language subset render.py builds by
// allow-list; "dev" (Developer) draws everything. The mode is part of the URL (#/tab/key?mode=dev, or ?mode=dev before
// the hash), then the choice saved in localStorage, then "user". A link to something only Developer mode has switches
// to Developer mode and says so.
(function () {
  "use strict";
  var model = JSON.parse(document.getElementById("model").textContent);
  var EX = window.EX = {
    model: model,
    tabList: model.tabs,
    tabs: {},
    panels: {},
    mode: "user",
    current: { tab: null, parts: [] }
  };
  var STORE_KEY = "subgen-explorer-mode";
  EX.isDev = function () { return EX.mode === "dev"; };
  EX.gateKey = function (id) {
    var steps = EX.model.skip.steps;
    for (var i = 0; i < steps.length; i++) {
      if (steps[i].kind === "gate" && steps[i].ident === id) return steps[i].key;
      var gates = steps[i].gates || [];
      for (var j = 0; j < gates.length; j++) if (gates[j].ident === id) return gates[j].key;
    }
    return "gate-" + id;
  };
  EX.visibleTabs = function (mode) {
    return EX.tabList.filter(function (t) { return t.audience !== "dev" || (mode || EX.mode) === "dev"; });
  };

  // ---- DOM helper: h("div", {class: "x", href: "..."}, "text", childNode, [more]) ----
  function append(parent, child) {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) { child.forEach(function (c) { append(parent, c); }); return; }
    if (typeof child === "object") parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  }
  EX.h = function (tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") el.className = v;
        else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
        else if (v === true) el.setAttribute(k, "");
        else el.setAttribute(k, v);
      });
    }
    for (var i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  };
  var h = EX.h;
  EX.clear = function (el) { while (el.firstChild) el.removeChild(el.firstChild); return el; };
  EX.frag = function () {
    var f = document.createDocumentFragment();
    for (var i = 0; i < arguments.length; i++) append(f, arguments[i]);
    return f;
  };

  // README text uses `code` and **bold**; everything else is plain text.
  EX.rich = function (text) {
    var f = document.createDocumentFragment();
    String(text || "").split(/(`[^`]+`|\*\*[^*]+\*\*)/).forEach(function (part) {
      if (!part) return;
      if (part.charAt(0) === "`" && part.length > 2) f.appendChild(h("code", null, part.slice(1, -1)));
      else if (part.slice(0, 2) === "**" && part.length > 4) f.appendChild(h("strong", null, part.slice(2, -2)));
      else f.appendChild(document.createTextNode(part));
    });
    return f;
  };

  // ---- links to the source on the repository named in spec.toml [page] ----
  EX.srcUrl = function (file, line) {
    var m = EX.model.meta;
    return m.repo_url + "/blob/" + m.ref + "/" + file + (line ? "#L" + line : "");
  };
  EX.srcLink = function (file, line, label) {
    return h("a", { class: "src small", href: EX.srcUrl(file, line), target: "_blank", rel: "noopener" }, label || (file + ":" + line));
  };
  EX.codeBlock = function (file, ex, limit) {
    var lines = ex.text.split("\n");
    function pre(from, to) {
      var code = h("code");
      for (var i = from; i < to; i++) {
        var n = ex.start + i;
        code.appendChild(h("a", { class: "ln", href: EX.srcUrl(file, n), target: "_blank", rel: "noopener" }, n));
        code.appendChild(document.createTextNode(lines[i] + (i < to - 1 ? "\n" : "")));
      }
      return h("pre", { class: "code excerpt" }, code);
    }
    if (!limit || lines.length <= limit) return pre(0, lines.length);
    return EX.frag(pre(0, limit), h("details", { class: "more" },
      h("summary", null, "Show " + (lines.length - limit) + " more lines"), pre(limit, lines.length)));
  };
  EX.settingLinks = function (names, muted) {
    var out = [];
    (names || []).forEach(function (n, i) {
      if (i) out.push(", ");
      out.push(h("a", { href: "#/settings/" + encodeURIComponent(n), class: muted ? "muted" : null }, h("code", null, n)));
    });
    return out;
  };
  EX.messageList = function (file, messages) {
    if (!messages || !messages.length) return null;
    return h("ul", { class: "plain" }, messages.map(function (m) {
      return h("li", null, h("span", { class: "level" }, m.level), h("code", null, m.source), " ", EX.srcLink(file, m.line, "line " + m.line));
    }));
  };

  // End user text: setting names become links to the Settings tab; everything else stays plain text.
  var settingNames = null;
  EX.plain = function (text) {
    var f = document.createDocumentFragment();
    if (!settingNames) { settingNames = {}; model.user.settings.settings.forEach(function (s) { settingNames[s.name] = true; }); }
    String(text || "").split(/(\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b)/).forEach(function (part) {
      if (!part) return;
      if (settingNames[part]) f.appendChild(h("a", { href: EX.hash("settings", part) }, h("code", null, part)));
      else f.appendChild(document.createTextNode(part));
    });
    return f;
  };

  // ---- navigation ----
  // key is one path part or an array of parts; the link keeps the current audience unless one is given
  EX.hash = function (tab, key, mode) {
    var parts = Array.isArray(key) ? key : (key ? [key] : []);
    return "#/" + tab + parts.map(function (p) { return "/" + encodeURIComponent(p); }).join("") + "?mode=" + (mode || EX.mode);
  };
  // In end user mode: a link to the same place with the technical details
  EX.devLink = function (text) {
    return h("p", { class: "small dev-link" }, h("a", { href: EX.hash(EX.current.tab, EX.current.parts, "dev") }, text || "Technical details in Developer mode"));
  };
  EX.go = function (tab, key) {
    var hash = EX.hash(tab, key);
    if (location.hash === hash) route(); else location.hash = hash;
  };
  EX.highlight = function (el) {
    var old = document.querySelectorAll(".hl");
    for (var i = 0; i < old.length; i++) old[i].classList.remove("hl");
    if (el) el.classList.add("hl");
  };
  EX.closeDetail = function () {
    if (EX.current.parts.length) EX.go(EX.current.tab);
  };

  // The list on the left and the detail on the right on wide screens; the detail opens under the selected item on narrow ones.
  EX.makeSplit = function (listEl) {
    var panel = h("aside", { class: "panel", "aria-label": "Detail" });
    var root = h("div", { class: "split" }, listEl, panel);
    var mq = window.matchMedia("(min-width: 960px)");
    var state = { detail: null, host: null, inline: null };
    function removeInline() { if (state.inline && state.inline.parentNode) state.inline.parentNode.removeChild(state.inline); state.inline = null; }
    function empty() { EX.clear(panel); panel.classList.add("is-empty"); panel.hidden = false; }
    function place() {
      removeInline();
      if (!state.detail) { if (mq.matches) empty(); else panel.hidden = true; return; }
      if (mq.matches) {
        panel.classList.remove("is-empty");
        EX.clear(panel).appendChild(state.detail);
        panel.hidden = false;
        return;
      }
      panel.hidden = true;
      var box = h("div", { class: "inline-detail" }, state.detail);
      if (state.host && state.host.tagName === "TR") {
        var cols = state.host.children.length;
        state.inline = h("tr", { class: "inline-row" }, h("td", { colspan: cols }, box));
      } else {
        state.inline = box;
      }
      if (state.host && state.host.parentNode) state.host.parentNode.insertBefore(state.inline, state.host.nextSibling);
    }
    mq.addEventListener("change", place);
    return {
      root: root,
      show: function (detail, host) { state.detail = detail; state.host = host; place(); },
      clear: function () { state.detail = null; state.host = null; place(); }
    };
  };
  EX.detailHead = function (titleNode) {
    var title = h("h3", { tabindex: "-1", class: "detail-title" }, titleNode);
    return h("div", { class: "panel-head" }, title,
      h("button", { type: "button", class: "btn", onclick: EX.closeDetail, "aria-label": "Close detail (Esc)" }, "Close"));
  };

  function modeParam(query) {
    var m = /(?:^|[?&])mode=(user|dev)(?:&|$)/.exec(query || "");
    return m ? m[1] : null;
  }
  function storedMode() {
    try { var v = window.localStorage.getItem(STORE_KEY); return v === "dev" || v === "user" ? v : null; } catch (e) { return null; }
  }
  function storeMode(mode) {
    try { window.localStorage.setItem(STORE_KEY, mode); } catch (e) { /* storage can be off for file:// pages */ }
  }

  function parseHash() {
    var raw = location.hash.replace(/^#\/?/, ""), q = raw.indexOf("?");
    var query = q >= 0 ? raw.slice(q + 1) : "";
    if (q >= 0) raw = raw.slice(0, q);
    var parts = raw ? raw.split("/").map(function (p) { try { return decodeURIComponent(p); } catch (e) { return p; } }) : [];
    var tab = parts.shift() || "overview";
    if (!EX.tabs[tab] || !EX.tabList.some(function (t) { return t.id === tab; })) { parts = []; tab = "overview"; }
    return { tab: tab, parts: parts, mode: modeParam(query) || modeParam(location.search.slice(1)) };
  }

  // Does this route exist only in Developer mode? A developer-only tab, or a key the tab does not show end users.
  function needsDev(tab, parts) {
    var meta = EX.tabList.filter(function (t) { return t.id === tab; })[0];
    if (meta && meta.audience === "dev") return true;
    var t = EX.tabs[tab];
    return !!(t && t.devOnly && parts.length && t.devOnly(parts));
  }
  EX.needsDev = needsDev;

  // Switch the whole page to a mode: tabs are rebuilt from the other part of the model, search is re-indexed.
  function applyMode(mode) {
    if (EX.mode === mode && EX.modeApplied) return;
    EX.mode = mode;
    EX.modeApplied = true;
    document.documentElement.setAttribute("data-mode", mode);
    EX.tabList.forEach(function (t) {
      var tab = EX.tabs[t.id];
      if (tab) tab.built = false;
      if (EX.panels[t.id]) EX.clear(EX.panels[t.id]);
      var link = document.getElementById("tab-" + t.id);
      if (link) { link.hidden = t.audience === "dev" && mode !== "dev"; link.setAttribute("href", EX.hash(t.id)); }
    });
    var buttons = document.querySelectorAll(".mode-switch button");
    for (var i = 0; i < buttons.length; i++) buttons[i].setAttribute("aria-pressed", buttons[i].getAttribute("data-mode") === mode ? "true" : "false");
    var input = document.getElementById("search-input");
    if (input) input.placeholder = mode === "dev" ? "Search settings, functions, checks, flow steps" : "Search settings, steps, log lines, questions";
    if (EX.indexSearch) EX.indexSearch();
  }

  function setNote(text) {
    var note = document.getElementById("mode-note");
    if (!note) return;
    EX.clear(note);
    note.hidden = !text;
    if (text) note.appendChild(document.createTextNode(text));
  }

  function route() {
    var r = parseHash();
    var mode = r.mode || storedMode() || "user", note = "";
    if (mode === "user" && needsDev(r.tab, r.parts)) {
      mode = "dev";
      note = "Showing Developer mode: this item is only in Developer mode.";
    }
    applyMode(mode);
    // keep the address shareable: it always says which mode it shows
    var canonical = EX.hash(r.tab, r.parts);
    if (location.hash !== canonical && window.history && history.replaceState) {
      try { history.replaceState(null, "", canonical); } catch (e) { /* some file:// setups refuse; the page still works */ }
    }
    setNote(note);
    EX.current = r;
    var tab = EX.tabs[r.tab];
    EX.tabList.forEach(function (t) {
      var link = document.getElementById("tab-" + t.id), panel = EX.panels[t.id];
      var on = t.id === r.tab;
      link.setAttribute("aria-selected", on ? "true" : "false");
      link.tabIndex = on ? 0 : -1;
      panel.hidden = !on;
    });
    if (!tab.built) { tab.build(EX.panels[r.tab]); tab.built = true; }
    EX.highlight(null);
    if (tab.show) tab.show(r.parts);
    document.title = (EX.tabList.filter(function (t) { return t.id === r.tab; })[0].label) + " - Subgen logic explorer";
    if (!r.parts.length) window.scrollTo(0, 0);
    if (EX.focusNext) {
      EX.focusNext = false;
      var title = EX.panels[r.tab].querySelector(".detail-title");
      if (title) title.focus({ preventScroll: false });
    }
  }
  EX.route = route;

  // ---- search: settings, functions, checks and flow nodes, grouped by tab ----
  // In end user mode each tab's entries() returns only what that mode shows: settings, plain step titles, log lines
  // and questions, never function names or code.
  function buildSearch() {
    var entries = [];
    EX.indexSearch = function () {
      entries = [];
      EX.visibleTabs().forEach(function (t) {
        var tab = EX.tabs[t.id];
        if (tab && tab.entries) tab.entries(EX.model).forEach(function (e) { e.tab = t.id; e.tabLabel = t.label; entries.push(e); });
      });
      input.value = "";
      close();
    };
    var input = document.getElementById("search-input");
    var box = document.getElementById("search-results");
    var shown = [], active = -1;

    function close() { box.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; }
    function setActive(i) {
      var links = box.querySelectorAll("a");
      if (!links.length) return;
      active = (i + links.length) % links.length;
      for (var k = 0; k < links.length; k++) links[k].setAttribute("aria-selected", k === active ? "true" : "false");
      links[active].scrollIntoView({ block: "nearest" });
    }
    function open(entry) {
      close();
      input.value = "";
      EX.focusNext = true;
      EX.go(entry.tab, entry.key);
    }
    function run() {
      var q = input.value.trim().toLowerCase();
      EX.clear(box);
      shown = [];
      if (!q) { close(); return; }
      var words = q.split(/\s+/);
      var hits = entries.filter(function (e) {
        return words.every(function (w) { return e.hay.indexOf(w) >= 0; });
      });
      hits.sort(function (a, b) {
        var ra = a.label.toLowerCase().indexOf(q) === 0 ? 0 : (a.label.toLowerCase().indexOf(q) > 0 ? 1 : 2);
        var rb = b.label.toLowerCase().indexOf(q) === 0 ? 0 : (b.label.toLowerCase().indexOf(q) > 0 ? 1 : 2);
        return ra - rb || (a.label < b.label ? -1 : a.label > b.label ? 1 : 0);
      });
      if (!hits.length) {
        box.appendChild(h("p", { class: "muted" }, "Nothing matches \u201c" + input.value.trim() + "\u201d."));
      }
      EX.visibleTabs().forEach(function (t) {
        var group = hits.filter(function (e) { return e.tab === t.id; });
        if (!group.length) return;
        var list = h("ul");
        group.slice(0, 8).forEach(function (e) {
          shown.push(e);
          list.appendChild(h("li", null, h("a", { href: EX.hash(e.tab, e.key), role: "option", onclick: function (ev) { ev.preventDefault(); open(e); } },
            e.plain ? h("span", { class: "hit" }, e.label) : h("code", null, e.label), " ", h("span", { class: "kind" }, e.kind + (e.sub ? ", " + e.sub : "")))));
        });
        box.appendChild(h("h3", null, t.label + " (" + group.length + ")"));
        box.appendChild(list);
      });
      box.hidden = false;
      input.setAttribute("aria-expanded", "true");
      active = -1;
    }
    input.addEventListener("input", run);
    input.addEventListener("focus", function () { if (input.value.trim()) run(); });
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowDown") { ev.preventDefault(); if (box.hidden) run(); setActive(active + 1); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); setActive(active - 1); }
      else if (ev.key === "Enter") { if (active >= 0 && shown[active]) { ev.preventDefault(); open(shown[active]); } else if (shown[0]) { ev.preventDefault(); open(shown[0]); } }
      else if (ev.key === "Escape") { if (!box.hidden) { ev.stopPropagation(); close(); } }
    });
    document.addEventListener("click", function (ev) {
      if (!ev.target.closest || !ev.target.closest(".search")) close();
    });
  }

  // ---- page shell ----
  EX.boot = function () {
    var app = EX.clear(document.getElementById("app"));
    var themes = ["system", "light", "dark"], themeIndex = 0;
    var themeBtn = h("button", { type: "button", class: "btn", "aria-label": "Colour theme" }, "Theme: system");
    themeBtn.addEventListener("click", function () {
      themeIndex = (themeIndex + 1) % themes.length;
      var t = themes[themeIndex];
      if (t === "system") document.documentElement.removeAttribute("data-theme");
      else document.documentElement.setAttribute("data-theme", t);
      themeBtn.textContent = "Theme: " + t;
    });
    var input = h("input", { id: "search-input", type: "search", autocomplete: "off", placeholder: "Search",
      "aria-label": "Search the explorer", role: "combobox", "aria-expanded": "false", "aria-controls": "search-results" });
    var results = h("div", { id: "search-results", class: "results", role: "listbox", hidden: true });
    var tabs = h("nav", { class: "tabs", role: "tablist", "aria-label": "Sections" }, EX.tabList.map(function (t) {
      return h("a", { id: "tab-" + t.id, role: "tab", href: "#/" + t.id, "aria-selected": "false", tabindex: "-1", "aria-controls": "panel-" + t.id,
        onclick: function (ev) { ev.preventDefault(); EX.go(t.id); } }, t.label);
    }));
    tabs.addEventListener("keydown", function (ev) {
      var list = EX.visibleTabs(), i = list.map(function (t) { return t.id; }).indexOf(EX.current.tab);
      var n = list.length, to = null;
      if (ev.key === "ArrowRight") to = (i + 1) % n;
      else if (ev.key === "ArrowLeft") to = (i + n - 1) % n;
      else if (ev.key === "Home") to = 0;
      else if (ev.key === "End") to = n - 1;
      if (to === null) return;
      ev.preventDefault();
      EX.go(list[to].id);
      document.getElementById("tab-" + list[to].id).focus();
    });
    // The audience switch. Choosing a mode saves it; if the current item exists only in Developer mode, End user
    // mode opens the tab (or the overview) instead.
    var modeSwitch = h("div", { class: "mode-switch", role: "group", "aria-label": "Audience" },
      [["user", "End user"], ["dev", "Developer"]].map(function (m) {
        return h("button", { type: "button", "data-mode": m[0], "aria-pressed": "false", onclick: function () {
          storeMode(m[0]);
          var tab = EX.current.tab, parts = EX.current.parts;
          if (m[0] === "user" && needsDev(tab, parts)) parts = [];
          if (m[0] === "user" && needsDev(tab, [])) tab = "overview";
          var hash = EX.hash(tab, parts, m[0]);
          if (location.hash === hash) route(); else location.hash = hash;
        } }, m[1]);
      }));
    app.appendChild(h("header", { class: "site" },
      h("div", { class: "site-top" }, h("h1", { class: "site-title" }, "Subgen logic explorer"),
        h("div", { class: "search" }, input, results), modeSwitch, themeBtn),
      tabs,
      h("p", { id: "mode-note", class: "mode-note", role: "status", hidden: true })));
    var main = h("main", { id: "main" });
    EX.tabList.forEach(function (t) {
      var panel = h("section", { class: "tab-panel", id: "panel-" + t.id, role: "tabpanel", "aria-labelledby": "tab-" + t.id, hidden: true });
      EX.panels[t.id] = panel;
      main.appendChild(panel);
    });
    app.appendChild(main);
    buildSearch();
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && !ev.defaultPrevented) EX.closeDetail();
    });
    window.addEventListener("hashchange", route);
    route();
  };
})();
