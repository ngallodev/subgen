// FAQ: questions people ask about skipped files, tied to the settings, skip steps, flows and code lines they depend on.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;

  function links(label, items) {
    if (!items.length) return null;
    var out = [h("strong", null, label + " ")];
    items.forEach(function (it, i) { if (i) out.push(", "); out.push(it); });
    return h("p", { class: "small faq-links" }, out);
  }
  function codeList(label, items) {
    if (!items.length) return null;
    return h("div", { class: "small faq-links" }, h("strong", null, label), h("ul", { class: "plain" }, items.map(function (it) { return h("li", null, it); })));
  }

  function stepLabel(key) {
    var s = EX.model.skip.steps.filter(function (x) { return x.key === key; })[0];
    if (!s) return key;
    return s.kind === "check" ? "check " + s.ident : s.kind === "gate" ? "gate " + s.ident : s.kind === "recheck" ? "dequeue recheck" : "queue";
  }

  EX.tabs.faq = {
    entries: function (model) {
      var items = EX.isDev() ? (model.faq || []) : (model.user.faq || []);
      return items.map(function (e) {
        return EX.isDev()
          ? { kind: "question", label: e.question, key: e.id, hay: [e.question, e.answer.join(" "), e.settings.join(" ")].join(" ").toLowerCase() }
          : { kind: "question", label: e.question, key: e.id, hay: e.question.toLowerCase(), plain: true };
      });
    },
    devOnly: function (parts) {
      return EX.isDev() && !(EX.model.user.faq || []).some(function (e) { return e.id === parts[0]; });
    },
    build: function (root) {
      var tab = this, list = h("div", { class: "faq" }), dev = EX.isDev();
      tab.items = {};
      (dev ? (EX.model.faq || []) : (EX.model.user.faq || [])).forEach(function (e) {
        var body = h("div", { class: "faq-body" });
        e.answer.forEach(function (p) { body.appendChild(h("p", { class: "prose" }, dev ? EX.rich(p) : EX.plain(p))); });
        if (e.stale) body.appendChild(h("p", { class: "stale-text" }, "May be out of date: " + e.stale));
        if (e.unanchored) body.appendChild(h("p", { class: "note small prose" }, e.unanchored));
        var stepName = dev ? stepLabel : EX.userStepLabel;
        [links("Settings:", e.settings.map(function (n) { return EX.settingLinks([n])[0]; })),
         links("Skip steps:", e.steps.map(function (k) { return h("a", { href: EX.hash("skip-rules", k) }, stepName(k)); })),
         links("Flows:", e.flows.map(function (k) { return h("a", { href: EX.hash("flows", k.split(":")) }, dev ? k.replace(":", " / ") : k.split(":").join(" / ")); })),
         dev ? codeList("In the code:", e.refs.map(function (r) {
           return h("span", null, EX.srcLink(EX.model.meta.subgen_file, r.line, r.label), " ", h("code", { class: "nowrap" }, r.symbol + ":" + r.line));
         })) : null,
         dev ? null : EX.devLink("The code behind this answer, in Developer mode")
        ].forEach(function (x) { if (x) body.appendChild(x); });
        var det = h("details", { class: "faq-item" + (e.stale ? " stale" : ""), id: "faq-" + e.id },
          h("summary", null, e.question, e.stale ? h("span", { class: "step-sub flag" }, "May be out of date") : null), body);
        det.addEventListener("toggle", function () { if (det.open && EX.current.parts[0] !== e.id && !tab.opening) EX.go("faq", e.id); });
        tab.items[e.id] = det;
        list.appendChild(det);
      });
      root.appendChild(EX.frag(h("h2", null, "FAQ"),
        h("p", { class: "lead prose" }, dev ? "Why a file is or is not picked up. Each answer links to the settings, skip steps and code it depends on." : EX.model.user.lead.faq),
        list));
    },
    show: function (parts) {
      var tab = this, it = parts[0] ? tab.items[parts[0]] : null;
      EX.highlight(null);
      if (!it) return;
      tab.opening = true;
      it.open = true;
      tab.opening = false;
      EX.highlight(it);
      it.scrollIntoView({ block: "start" });
    }
  };
})();
