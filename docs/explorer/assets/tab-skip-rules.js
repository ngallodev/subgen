// Skip rules: the chain a file goes through, as a vertical stepper. A step opens its detail on the right.
// Developer mode shows the code of each step; End user mode reads model.user.skip: plain titles and explanations,
// how to change the outcome, the settings involved and what the log shows, and no code.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h, SUBGEN = "subgen.py";

  function stepLabel(s) {
    if (s.kind === "check") return "Check " + s.ident;
    if (s.kind === "gate") return "Gate";
    if (s.kind === "queue") return "Queue";
    return "Recheck";
  }

  function sourceDetails(s, label) {
    var det = h("details", { class: "more" },
      h("summary", null, "Source of " + label + ((s.depends_on || []).length ? " and the functions it calls" : "")),
      EX.codeBlock(SUBGEN, s.excerpt));
    (s.depends_on || []).forEach(function (d) {
      det.appendChild(h("h4", null, h("code", null, d.name), " ", EX.srcLink(SUBGEN, d.line)));
      det.appendChild(EX.codeBlock(SUBGEN, d.excerpt));
    });
    return det;
  }

  function common(d, s) {
    if (s.stale) d.appendChild(h("p", { class: "stale-text" }, s.stale));
    if (s.explain) d.appendChild(h("p", null, s.explain));
    if (s.comment) d.appendChild(h("p", { class: "muted" }, "Code comment: " + s.comment));
    var names = (s.settings || []).concat(s.via || []);
    if (names.length) d.appendChild(h("p", null, "Settings: ", EX.settingLinks(s.settings), (s.via || []).length ? [(s.settings || []).length ? ", " : "", EX.settingLinks(s.via, true)] : null));
    if (s.messages && s.messages.length) { d.appendChild(h("h4", null, "Log messages")); d.appendChild(EX.messageList(SUBGEN, s.messages)); }
    else if (s.kind === "check" || s.kind === "gate") d.appendChild(h("p", { class: "muted" }, "Writes no skip message."));
  }

  function detail(s) {
    var d = h("div", null, EX.detailHead(s.kind === "check" ? "Check " + s.ident : s.kind === "gate" ? "Gate: " + s.ident : s.kind === "recheck" ? "Recheck: " + s.ident : s.title));
    d.appendChild(h("p", { class: "muted" }, s.kind === "queue" ? "In " : "At ", EX.srcLink(SUBGEN, s.line, SUBGEN + ":" + s.line)));
    if (s.kind === "gate") {
      d.appendChild(h("p", { class: "muted" }, s.stops));
      common(d, s);
      d.appendChild(h("p", null, "Code: ", h("code", null, s.test)));
      if (s.inner) {
        d.appendChild(h("h4", null, "Inside has_audio"));
        d.appendChild(h("ul", { class: "plain" }, s.inner.steps.map(function (st) {
          return h("li", null, h("code", null, st.test), " ", EX.srcLink(SUBGEN, st.line, "line " + st.line), EX.messageList(SUBGEN, st.messages));
        })));
        d.appendChild(EX.messageList(SUBGEN, s.inner.messages));
      }
      d.appendChild(sourceDetails(s, "gate " + s.ident));
    } else if (s.kind === "check") {
      if (s.never_skips) d.appendChild(h("p", { class: "muted" }, "This step only looks something up. It never skips a file."));
      common(d, s);
      d.appendChild(sourceDetails(s, "check " + s.ident));
    } else if (s.kind === "queue") {
      d.appendChild(h("p", null, s.explain));
      (s.gates || []).forEach(function (g) {
        d.appendChild(h("h4", null, "Gate: ", h("code", null, g.ident)));
        common(d, g);
        d.appendChild(h("p", null, "Code: ", h("code", null, g.test)));
        d.appendChild(sourceDetails(g, "gate " + g.ident));
      });
    } else {
      common(d, s);
      d.appendChild(h("h4", null, "Where the worker calls it"));
      d.appendChild(h("ul", { class: "plain" }, s.call_sites.map(function (c) {
        return h("li", null, "Called by ", h("code", null, c.function), " ", EX.srcLink(SUBGEN, c.line), EX.messageList(SUBGEN, c.messages));
      })));
      d.appendChild(sourceDetails(s, "the recheck"));
    }
    return d;
  }

  // ---- End user mode ----
  function userStepTitle(s) { return s.kind === "check" ? "Check " + s.ident : s.title; }
  function userBody(d, s) {
    if (s.stale) d.appendChild(h("p", { class: "stale-text" }, s.stale));
    if (s.explain) d.appendChild(h("p", { class: "prose" }, EX.plain(s.explain)));
    else if (s.no_plain) d.appendChild(h("p", { class: "muted" }, "No plain-language description yet. Developer mode shows the technical details."));
    if (s.never_skips) d.appendChild(h("p", { class: "muted" }, "This step never skips a file."));
    if (s.fix) { d.appendChild(h("h4", null, "How to change the outcome")); d.appendChild(h("p", { class: "prose" }, EX.plain(s.fix))); }
    if (s.settings && s.settings.length) d.appendChild(h("p", null, "Settings that affect it: ", EX.settingLinks(s.settings)));
    if (s.logs && s.logs.length) {
      d.appendChild(h("h4", null, "What your log shows"));
      d.appendChild(h("ul", { class: "plain logs" }, s.logs.map(function (l) { return h("li", null, h("samp", null, l.text)); })));
      d.appendChild(h("p", { class: "muted small" }, "\u2026 stands for the file name or a value."));
    }
  }
  function userDetail(s) {
    var d = h("div", null, EX.detailHead(userStepTitle(s)));
    if (s.kind === "check") d.appendChild(h("p", { class: "step-plain-title" }, s.title));
    userBody(d, s);
    (s.gates || []).forEach(function (g) { d.appendChild(h("h4", null, g.title)); userBody(d, g); });
    d.appendChild(EX.devLink("The code of this step, in Developer mode"));
    return d;
  }

  EX.tabs["skip-rules"] = {
    devOnly: function (parts) {
      var key = parts[0];
      return EX.model.skip.steps.some(function (s) { return s.key === key && s.kind !== "group"; }) &&
        !EX.model.user.skip.steps.some(function (s) { return s.key === key; });
    },
    entries: function (model) {
      var out = [];
      if (!EX.isDev()) {
        model.user.skip.steps.forEach(function (s) {
          if (s.kind === "group") return;
          out.push({ kind: s.kind === "check" ? "skip check " + s.ident : "step", label: s.title, key: s.key, plain: true,
            hay: [userStepTitle(s), s.title, s.explain, s.fix, s.settings.join(" "), s.logs.map(function (l) { return l.text; }).join(" "),
              (s.gates || []).map(function (g) { return g.title + " " + g.explain; }).join(" ")].join(" ").toLowerCase() });
        });
        return out;
      }
      model.skip.steps.forEach(function (s) {
        if (s.kind === "group") return;
        var label = s.kind === "check" ? "check " + s.ident : s.kind === "gate" ? s.ident : s.kind === "recheck" ? s.ident : "queue";
        out.push({ kind: s.kind === "check" ? "skip check" : s.kind === "recheck" ? "recheck" : s.kind === "gate" ? "admission gate" : "step",
          label: label, sub: s.title, key: s.key,
          hay: [label, s.title, s.explain, (s.settings || []).join(" "), (s.helpers || []).join(" "), (s.depends_on || []).map(function (d) { return d.name; }).join(" ")].join(" ").toLowerCase() });
        (s.helpers || []).concat((s.depends_on || []).map(function (d) { return d.name; })).forEach(function (f) {
          if (!out.some(function (e) { return e.label === f && e.kind === "function" && e.key === s.key; }))
            out.push({ kind: "function", label: f, sub: "used by " + label, key: s.key, hay: f.toLowerCase() });
        });
      });
      return out;
    },

    build: function (root) {
      var dev = EX.isDev(), skip = dev ? EX.model.skip : EX.model.user.skip, items = {}, self = this;
      var list = h("ol", { class: "stepper" });
      var stageEls = {};
      skip.stages.forEach(function (st) {
        var li = dev
          ? h("li", { class: "stage" }, h("h3", null, st.title), h("p", null, st.text + " "), h("span", { class: "small" }, "In ", h("code", null, st.where), " ", EX.srcLink(SUBGEN, st.line)))
          : h("li", { class: "stage" }, h("h3", null, st.title), h("p", null, EX.plain(st.text)));
        stageEls[st.id] = li;
        list.appendChild(li);
      });
      var n = 0, byStage = {};
      skip.steps.forEach(function (s) {
        var anchor = byStage[s.stage] || stageEls[s.stage];
        var li;
        if (s.kind === "group") {
          li = h("li", { class: "group-label" }, s.ident + ". " + s.title);
        } else {
          n++;
          li = h("li", { class: "step" + (s.stale ? " stale" : ""), id: "step-" + s.key },
            h("span", { class: "marker", "aria-hidden": "true" }, s.kind === "check" ? s.ident : s.kind === "queue" ? "Q" : s.kind === "recheck" ? "R" : n),
            h("a", { class: "step-link", href: EX.hash("skip-rules", s.key) },
              h("span", { class: "step-title" }, dev ? stepLabel(s) + (s.kind === "gate" ? ": " + s.ident : "") : userStepTitle(s)),
              dev || s.kind === "check" ? h("span", { class: "step-sub" }, s.title) : null,
              s.stale ? h("span", { class: "step-sub flag" }, "May be out of date") : null));
          items[s.key] = { li: li, s: s };
        }
        anchor.parentNode.insertBefore(li, anchor.nextSibling);
        byStage[s.stage] = li;
      });
      var split = EX.makeSplit(list);
      self.split = split; self.items = items;
      root.appendChild(EX.frag(
        h("h2", null, "Skip rules"),
        h("p", { class: "lead" }, !dev ? EX.model.user.lead["skip-rules"] : "A file is checked by the admission gates, then by the skip checks in order. The first check that fires decides; the ones after it are not reached. " +
          "A file that passes everything is queued, and a worker looks once more for an existing subtitle when it takes the job off the queue. " +
          "For one file, use the Simulator or ask a running server."),
        split.root));
    },

    show: function (parts) {
      var tab = EX.tabs["skip-rules"], it = parts[0] ? tab.items[parts[0]] : null;
      var old = document.querySelectorAll(".stepper .step.selected");
      for (var i = 0; i < old.length; i++) old[i].classList.remove("selected");
      if (!it) { tab.split.clear(); return; }
      it.li.classList.add("selected");
      tab.split.show(EX.isDev() ? detail(it.s) : userDetail(it.s), it.li);
      EX.highlight(it.li.querySelector(".step-link"));
      it.li.scrollIntoView({ block: "nearest" });
    }
  };
})();
