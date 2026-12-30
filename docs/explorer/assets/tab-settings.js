// Settings: every environment variable, filter chips by README section and a detail panel. Developer mode adds the
// "Used in" column and the code behind each setting; End user mode reads model.user.settings (default, type, README
// text and the skip steps a setting affects). README text is the user documentation and is shown as written
// (class readme-text).
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;
  var SHOWN_USES = 3, EXCERPT_LINES = 12, SHORT = 150;

  function stepKey(c) {
    if (c.kind === "check") return c.id;
    if (c.kind === "recheck") return "recheck";
    return EX.gateKey(c.id);
  }
  EX.chainBadge = function (c, compact) {
    var label = c.kind === "check" ? "check " + c.id : c.kind === "gate" ? (compact ? "gate" : "gate " + c.id) : "dequeue recheck";
    if (c.kind === "gate" && c.id === "should_skip_file") return h("a", { class: "badge", href: EX.hash("skip-rules") }, label);
    return h("a", { class: "badge", href: EX.hash("skip-rules", stepKey(c)) }, label + (c.via ? " (helper)" : ""));
  };
  EX.stepKey = stepKey;

  function short(text) {
    var plain = text.replace(/[`*]/g, "");
    return plain.length > SHORT ? plain.slice(0, SHORT).replace(/\s+\S*$/, "") + "..." : plain;
  }

  function useLabel(u) { return u.function === "<module>" ? "module level" : u.function; }

  function detail(s) {
    var d = h("div", null, EX.detailHead(h("code", null, s.name)));
    d.appendChild(h("p", { class: "muted" }, "Defined at ", EX.srcLink(s.file, s.line)));
    if (s.description) d.appendChild(h("p", null, EX.rich(s.description)));
    else d.appendChild(h("p", { class: "muted" }, "Not documented in the README."));
    d.appendChild(h("h4", null, "Parsing"));
    var dl = h("dl", { class: "facts" },
      h("dt", null, "Environment variable"), h("dd", null, h("code", null, s.name)));
    if (s.legacy.length) {
      dl.appendChild(h("dt", null, "Old name"));
      dl.appendChild(h("dd", null, s.legacy.map(function (n, i) { return [i ? ", " : "", h("code", null, n)]; })));
    }
    dl.appendChild(h("dt", null, "Type")); dl.appendChild(h("dd", null, s.type));
    dl.appendChild(h("dt", null, "Conversion"));
    dl.appendChild(h("dd", null, s.converters.length ? h("code", null, s.converters.join(" then ")) : "none, kept as text"));
    dl.appendChild(h("dt", null, "Default, as written"));
    dl.appendChild(h("dd", null, h("a", { href: EX.srcUrl(s.file, s.parse_line), target: "_blank", rel: "noopener" }, h("code", null, s.default_source || "no default"))));
    dl.appendChild(h("dt", null, "README section")); dl.appendChild(h("dd", null, s.section));
    d.appendChild(dl);
    if (s.statement) {
      d.appendChild(h("p", { class: "muted small" }, "Read at " + s.file + ":" + s.parse_line));
      d.appendChild(EX.codeBlock(s.file, s.statement, EXCERPT_LINES));
    }
    d.appendChild(h("h4", null, "Uses (" + s.uses.length + ")"));
    if (!s.uses.length) d.appendChild(h("p", { class: "muted" }, "The value is not used by name in any function of subgen.py or launcher.py; it is read where shown above."));
    s.uses.forEach(function (u) {
      var box = h("div", { class: "use" }, h("div", { class: "head" },
        h("code", null, useLabel(u)), EX.srcLink(u.file, u.line), u.chain.map(function (c) { return EX.chainBadge(c); })));
      if (u.doc) box.appendChild(h("p", { class: "muted small" }, u.doc));
      box.appendChild(EX.codeBlock(u.file, u.excerpt, EXCERPT_LINES));
      if (u.messages.length) { box.appendChild(h("p", { class: "small" }, "Log message:")); box.appendChild(EX.messageList(u.file, u.messages)); }
      if (u.returns_skip) box.appendChild(h("p", null, h("strong", null, "This branch returns skip.")));
      d.appendChild(box);
    });
    return d;
  }

  // End user detail: no code, no line numbers, no function names
  EX.userStepLabel = function (key) {
    var s = EX.model.user.skip.steps.filter(function (x) { return x.key === key; })[0];
    if (!s) return key;
    return s.kind === "check" ? "Check " + s.ident + ": " + s.title : s.title;
  };
  function userDetail(s) {
    var d = h("div", null, EX.detailHead(h("code", null, s.name)));
    d.appendChild(s.description ? h("p", { class: "readme-text" }, EX.rich(s.description)) : h("p", { class: "muted" }, "Not documented in the README."));
    var dl = h("dl", { class: "facts" },
      h("dt", null, "Default"), h("dd", null, h("code", null, s.default)),
      h("dt", null, "Value"), h("dd", null, s.type));
    if (s.legacy.length) {
      dl.appendChild(h("dt", null, s.legacy.length > 1 ? "Old names" : "Old name"));
      dl.appendChild(h("dd", null, s.legacy.map(function (n, i) { return [i ? ", " : "", h("code", null, n)]; }), " (still read)"));
    }
    dl.appendChild(h("dt", null, "README section")); dl.appendChild(h("dd", null, s.section));
    d.appendChild(dl);
    if (s.affects.length) {
      d.appendChild(h("h4", null, "Skip steps it affects"));
      d.appendChild(h("ul", { class: "plain" }, s.affects.map(function (k) { return h("li", null, h("a", { href: EX.hash("skip-rules", k) }, EX.userStepLabel(k))); })));
    }
    d.appendChild(EX.devLink("Where the code reads it, in Developer mode"));
    return d;
  }

  function markSelected(tr) {
    var old = document.querySelectorAll("table.settings tr.selected");
    for (var i = 0; i < old.length; i++) old[i].classList.remove("selected");
    if (tr) tr.classList.add("selected");
  }

  EX.tabs.settings = {
    entries: function (model) {
      if (!EX.isDev()) {
        return model.user.settings.settings.map(function (s) {
          return { kind: "setting", label: s.name, sub: s.section, key: s.name,
            hay: [s.name, s.legacy.join(" "), s.description, s.default].join(" ").toLowerCase() };
        });
      }
      var out = [], fns = {};
      model.settings.forEach(function (s) {
        out.push({ kind: "setting", label: s.name, sub: s.section, key: s.name,
          hay: [s.name, s.legacy.join(" "), s.description, s.default].join(" ").toLowerCase() });
        s.uses.forEach(function (u) {
          if (u.function === "<module>") return;
          (fns[u.function] = fns[u.function] || []).push(s.name);
        });
      });
      Object.keys(fns).sort().forEach(function (f) {
        var names = fns[f].filter(function (n, i, a) { return a.indexOf(n) === i; });
        out.push({ kind: "function", label: f, sub: "reads " + names.slice(0, 2).join(", ") + (names.length > 2 ? " and " + (names.length - 2) + " more" : ""),
          key: names[0], hay: (f + " " + names.join(" ")).toLowerCase() });
      });
      return out;
    },

    build: function (root) {
      var dev = EX.isDev(), rows = {}, active = "All", query = "", self = this;
      var model = dev ? EX.model : EX.model.user.settings, cols = dev ? 3 : 2;
      var sectionCount = {};
      model.settings.forEach(function (s) { sectionCount[s.section] = (sectionCount[s.section] || 0) + 1; });
      var count = h("span", { class: "muted", role: "status", "aria-live": "polite" });
      var empty = h("p", { class: "muted", hidden: true }, "No setting matches.");
      var input = h("input", { type: "search", autocomplete: "off", "aria-label": "Filter settings", placeholder: "Filter by name, old name, default or description" });
      var chipEls = {};
      var chips = h("div", { class: "chips", role: "group", "aria-label": "README section" });
      ["All"].concat(model.sections).forEach(function (name) {
        var n = name === "All" ? model.settings.length : sectionCount[name];
        var b = h("button", { type: "button", class: "chip", "aria-pressed": name === "All" ? "true" : "false",
          onclick: function () { active = name; sync(); apply(); } }, name + " (" + n + ")");
        chipEls[name] = b;
        chips.appendChild(b);
      });
      function sync() { Object.keys(chipEls).forEach(function (k) { chipEls[k].setAttribute("aria-pressed", k === active ? "true" : "false"); }); }

      var tbody = h("tbody");
      var lastSection = null, sectionRows = {};
      model.settings.forEach(function (s) {
        if (s.section !== lastSection) {
          lastSection = s.section;
          sectionRows[s.section] = h("tr", { class: "section-row" }, h("th", { colspan: cols, scope: "colgroup" }, s.section));
          tbody.appendChild(sectionRows[s.section]);
        }
        if (!dev) {
          var utr = h("tr", { class: "row", id: "setting-" + s.name },
            h("th", { scope: "row" },
              h("a", { class: "setting-name", href: EX.hash("settings", s.name) }, h("code", null, s.name)),
              h("div", { class: "muted small", title: s.default }, "default ", h("code", null, s.default.length > 28 ? s.default.slice(0, 27) + "\u2026" : s.default)),
              s.legacy.length ? h("div", { class: "muted small" }, s.legacy.length > 1 ? s.legacy.length + " old names" : "has an old name") : null),
            h("td", { class: "desc readme-text" }, s.description ? short(s.description) : h("span", { class: "muted" }, "Not documented in the README.")));
          utr.addEventListener("click", function (ev) { if (!ev.target.closest("a")) EX.go("settings", s.name); });
          utr.hay = [s.name, s.legacy.join(" "), s.default, s.description].join(" ").toLowerCase();
          rows[s.name] = { tr: utr, s: s };
          tbody.appendChild(utr);
          return;
        }
        var byFn = [];
        s.uses.forEach(function (u) { if (!byFn.some(function (x) { return x.function === u.function; })) byFn.push(u); });
        var uses = byFn.slice(0, SHOWN_USES).map(function (u) {
          return h("li", null, h("a", { href: EX.srcUrl(u.file, u.line), target: "_blank", rel: "noopener" }, h("code", null, useLabel(u))),
            u.chain.filter(function (c) { return !c.via; }).slice(0, 1).map(function (c) { return EX.chainBadge(c, true); }));
        });
        var usedCell = s.uses.length
          ? [h("ul", { class: "used" }, uses), byFn.length > SHOWN_USES ? h("span", { class: "muted small" }, "and " + (byFn.length - SHOWN_USES) + " more functions") : null]
          : h("span", { class: "muted small" }, "read at startup, ", EX.srcLink(s.file, s.line));
        var tr = h("tr", { class: "row", id: "setting-" + s.name },
          h("th", { scope: "row" },
            h("a", { class: "setting-name", href: EX.hash("settings", s.name) }, h("code", null, s.name)),
            h("div", { class: "muted small", title: s.default }, "default ", h("code", null, s.default.length > 28 ? s.default.slice(0, 27) + "\u2026" : s.default)),
            s.legacy.length ? h("div", { class: "muted small" }, s.legacy.length > 1 ? s.legacy.length + " old names" : "has an old name") : null),
          h("td", { class: "desc" }, s.description ? short(s.description) : h("span", { class: "muted" }, "Not documented in the README.")),
          h("td", { class: "used-cell" }, usedCell));
        tr.addEventListener("click", function (ev) { if (!ev.target.closest("a")) EX.go("settings", s.name); });
        tr.hay = [s.name, s.legacy.join(" "), s.default, s.description, s.uses.map(useLabel).join(" ")].join(" ").toLowerCase();
        rows[s.name] = { tr: tr, s: s };
        tbody.appendChild(tr);
      });
      var table = h("table", { class: "settings" },
        h("thead", null, h("tr", null, h("th", { scope: "col" }, "Setting and default"), h("th", { scope: "col" }, "What it does"), dev ? h("th", { scope: "col" }, "Used in") : null)),
        tbody);

      function apply() {
        var q = query.trim().toLowerCase(), shown = 0, visibleSection = {};
        Object.keys(rows).forEach(function (name) {
          var r = rows[name];
          var hit = (active === "All" || r.s.section === active) && (!q || q.split(/\s+/).every(function (w) { return r.tr.hay.indexOf(w) >= 0; }));
          r.tr.hidden = !hit;
          if (hit) { shown++; visibleSection[r.s.section] = true; }
        });
        Object.keys(sectionRows).forEach(function (sec) { sectionRows[sec].hidden = !visibleSection[sec]; });
        empty.hidden = shown !== 0;
        count.textContent = shown + " of " + model.settings.length + " settings";
      }
      input.addEventListener("input", function () { query = input.value; apply(); });

      var split = EX.makeSplit(h("div", null, h("div", { class: "table-wrap" }, table), empty));
      self.split = split; self.rows = rows;
      self.reset = function () { active = "All"; query = ""; input.value = ""; sync(); apply(); };
      root.appendChild(EX.frag(
        h("h2", null, "Settings"),
        h("p", { class: "lead" }, dev ? "Every environment variable the code reads, with its default and where it is used."
          : EX.model.user.lead.settings),
        h("div", { class: "toolbar" }, input, count), chips, split.root));
      apply();
    },

    show: function (parts) {
      var tab = EX.tabs.settings, r = parts[0] ? tab.rows[parts[0]] : null;
      if (!r) { tab.split.clear(); markSelected(null); return; }
      if (r.tr.hidden) tab.reset();
      markSelected(r.tr);
      tab.split.show(EX.isDev() ? detail(r.s) : userDetail(r.s), r.tr);
      EX.highlight(r.tr);
      r.tr.scrollIntoView({ block: "nearest" });
    }
  };
})();
