// Flows: SVG diagrams laid out by the build. A node opens its detail (source excerpt, settings, explanation);
// a scenario button highlights one path and dims the rest. End user mode draws model.user.flows: the same geometry
// with plain labels and explanations, no symbol, line or source, and without the flows marked developer-only.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h, NS = "http://www.w3.org/2000/svg", SUBGEN = "subgen.py";
  var KIND_NAMES = { event: "starts here", decision: "decision", action: "step", stop: "the file stops here", queue: "queue or storage" };

  function s(tag, attrs) {
    var el = document.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    for (var i = 2; i < arguments.length; i++) if (arguments[i]) el.appendChild(arguments[i]);
    return el;
  }
  function points(list) { return list.map(function (p) { return p[0] + "," + p[1]; }).join(" "); }

  function shape(n) {
    var x = n.x, y = n.y, w = n.w, hh = n.h, cy = y + hh / 2;
    if (n.kind === "decision") return s("polygon", { points: points([[x + 16, y], [x + w - 16, y], [x + w, cy], [x + w - 16, y + hh], [x + 16, y + hh], [x, cy]]), "class": "shape" });
    if (n.kind === "stop") return s("polygon", { points: points([[x + 8, y], [x + w - 8, y], [x + w, y + 8], [x + w, y + hh - 8], [x + w - 8, y + hh], [x + 8, y + hh], [x, y + hh - 8], [x, y + 8]]), "class": "shape" });
    if (n.kind === "event") return s("rect", { x: x, y: y, width: w, height: hh, rx: hh / 2, "class": "shape" });
    return s("rect", { x: x, y: y, width: w, height: hh, rx: 4, "class": "shape" });
  }

  function buildSvg(flow, onPick) {
    var svg = s("svg", { viewBox: "0 0 " + flow.width + " " + flow.height, width: flow.width, height: flow.height, "class": "flow-svg", role: "group", "aria-label": flow.title + " diagram" });
    var defs = s("defs", null,
      s("marker", { id: "arrow-" + flow.id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto-start-reverse" }, s("path", { d: "M 0 0 L 10 5 L 0 10 z", "class": "arrow" })),
      s("marker", { id: "arrow-on-" + flow.id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto-start-reverse" }, s("path", { d: "M 0 0 L 10 5 L 0 10 z", "class": "arrow on" })));
    svg.appendChild(defs);
    var edgeEls = [], nodeEls = {};
    flow.edges.forEach(function (e) {
      var g = s("g", { "class": "edge" });
      g.appendChild(s("polyline", { points: points(e.points), "class": "line", "marker-end": "url(#arrow-" + flow.id + ")", fill: "none" }));
      if (e.label) {
        var t = s("text", { x: e.lx, y: e.ly, "text-anchor": e.anchor, "class": "edge-label" });
        t.textContent = e.label;
        g.appendChild(t);
      }
      e.el = g; edgeEls.push(e);
      svg.appendChild(g);
    });
    flow.nodes.forEach(function (n) {
      var g = s("g", { "class": "node kind-" + n.kind + (n.stale ? " stale" : ""), tabindex: "0", role: "button", "data-id": n.id,
        "aria-label": n.label + " (" + KIND_NAMES[n.kind] + ")" + (n.stale ? ", may be out of date" : "") });
      g.appendChild(shape(n));
      if (n.kind === "queue") g.appendChild(s("rect", { x: n.x + 5, y: n.y + 5, width: n.w - 10, height: n.h - 10, rx: 2, "class": "inner" }));
      var t = s("text", { "text-anchor": "middle", "class": "label" });
      var top = n.y + n.h / 2 - (n.lines.length - 1) * 8.5 + 4.5;
      n.lines.forEach(function (line, i) {
        var ts = s("tspan", { x: n.x + n.w / 2, y: top + i * 17 });
        ts.textContent = line;
        t.appendChild(ts);
      });
      g.appendChild(t);
      if (n.stale) {
        var mark = s("text", { x: n.x + n.w - 6, y: n.y + 14, "text-anchor": "end", "class": "stale-mark" });
        mark.textContent = "may be out of date";
        g.appendChild(mark);
      }
      g.addEventListener("click", function () { onPick(n.id); });
      g.addEventListener("keydown", function (ev) { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onPick(n.id); } });
      nodeEls[n.id] = g;
      svg.appendChild(g);
    });
    return { svg: svg, nodes: nodeEls, edges: edgeEls };
  }

  function userDetail(flow, n) {
    var d = h("div", null, EX.detailHead(n.label));
    d.appendChild(h("p", { class: "muted" }, KIND_NAMES[n.kind].charAt(0).toUpperCase() + KIND_NAMES[n.kind].slice(1) + "."));
    if (n.stale) d.appendChild(h("p", { class: "stale-text" }, "May be out of date: " + n.stale));
    if (n.explain) d.appendChild(h("p", { class: "prose" }, EX.plain(n.explain)));
    else if (n.no_plain) d.appendChild(h("p", { class: "muted" }, "No plain-language description has been written for this yet. Developer mode has the technical details."));
    if (n.settings.length) d.appendChild(h("p", null, "Settings: ", EX.settingLinks(n.settings)));
    var inScenarios = flow.scenarios.filter(function (sc) { return sc.path.indexOf(n.id) >= 0; });
    if (inScenarios.length) d.appendChild(h("p", { class: "muted small" }, "On the paths: " + inScenarios.map(function (sc) { return sc.label; }).join("; ")));
    d.appendChild(EX.devLink("The code behind this step, in Developer mode"));
    return d;
  }

  function detail(flow, n, scenario) {
    var d = h("div", null, EX.detailHead(n.label));
    d.appendChild(h("p", { class: "muted" }, KIND_NAMES[n.kind] + ". In ", h("code", null, n.symbol), " ",
      n.line ? EX.srcLink(SUBGEN, n.line, SUBGEN + ":" + n.line) : null));
    if (n.stale) d.appendChild(h("p", { class: "stale-text" }, "May be out of date: " + n.stale));
    if (n.explain) d.appendChild(h("p", null, n.explain));
    if (n.settings.length) d.appendChild(h("p", null, "Settings: ", EX.settingLinks(n.settings)));
    var inScenarios = flow.scenarios.filter(function (sc) { return sc.path.indexOf(n.id) >= 0; });
    if (inScenarios.length) d.appendChild(h("p", { class: "muted small" }, "On the paths: " + inScenarios.map(function (sc) { return sc.label; }).join("; ")));
    if (n.excerpt) {
      d.appendChild(h("h4", null, "Source"));
      d.appendChild(EX.codeBlock(SUBGEN, n.excerpt));
    }
    return d;
  }

  function flowList() { return EX.isDev() ? EX.model.flows : EX.model.user.flows; }

  EX.tabs.flows = {
    devOnly: function (parts) {
      return EX.model.flows.some(function (f) { return f.id === parts[0]; }) && !EX.model.user.flows.some(function (f) { return f.id === parts[0]; });
    },
    entries: function (model) {
      var out = [];
      if (!EX.isDev()) {
        model.user.flows.forEach(function (f) {
          f.nodes.forEach(function (n) {
            out.push({ kind: "flow step", label: n.label, sub: f.title, key: [f.id, n.id], plain: true, hay: [n.label, n.explain, n.settings.join(" ")].join(" ").toLowerCase() });
          });
        });
        return out;
      }
      model.flows.forEach(function (f) {
        f.nodes.forEach(function (n) {
          out.push({ kind: "flow step", label: n.label, sub: f.title, key: [f.id, n.id], hay: [n.label, n.explain, n.symbol, n.settings.join(" ")].join(" ").toLowerCase() });
          if (!out.some(function (e) { return e.kind === "function" && e.label === n.symbol; }))
            out.push({ kind: "function", label: n.symbol, sub: "in " + f.title, key: [f.id, n.id], hay: n.symbol.toLowerCase() });
        });
      });
      return out;
    },

    build: function (root) {
      var flows = flowList(), self = this, built = {};
      self.state = { flow: flows[0].id, scenario: null };
      var picker = h("div", { class: "chips", role: "group", "aria-label": "Flow" });
      var pickEls = {};
      flows.forEach(function (f) {
        pickEls[f.id] = h("button", { type: "button", class: "chip", "aria-pressed": "false", onclick: function () { EX.go("flows", f.id); } }, f.title);
        picker.appendChild(pickEls[f.id]);
      });
      var title = h("h3"), intro = h("p", { class: "lead" });
      var scenarioBar = h("div", { class: "chips", role: "group", "aria-label": "Highlight a path" });
      var holder = h("div", { class: "flow-holder" });
      var legend = h("ul", { class: "flow-legend" }, ["event", "decision", "action", "stop", "queue"].map(function (k) {
        var sv = s("svg", { width: 28, height: 16, viewBox: "0 0 28 16", "aria-hidden": "true", "class": "flow-svg" });
        var g = s("g", { "class": "node kind-" + k });
        g.appendChild(shape({ kind: k, x: 1, y: 1, w: 26, h: 14 }));
        sv.appendChild(g);
        return h("li", null, sv, " " + { event: "start", decision: "decision", action: "step", stop: "file stops", queue: "queue or storage" }[k]);
      }));
      var split = EX.makeSplit(h("div", null, holder));
      self.split = split; self.pickEls = pickEls; self.title = title; self.intro = intro; self.holder = holder;
      self.scenarioBar = scenarioBar; self.diagrams = built;

      self.pick = function (nid) { EX.go("flows", [self.state.flow, nid]); };
      self.apply = function () {
        var f = flows.filter(function (x) { return x.id === self.state.flow; })[0], b = built[f.id];
        var sc = f.scenarios.filter(function (x) { return x.id === self.state.scenario; })[0];
        var on = {}, onEdge = {};
        if (sc) {
          sc.path.forEach(function (id) { on[id] = true; });
          sc.path.slice(1).forEach(function (id, i) { onEdge[sc.path[i] + ">" + id] = true; });
        }
        Object.keys(b.nodes).forEach(function (id) {
          b.nodes[id].classList.toggle("on", !!sc && !!on[id]);
          b.nodes[id].classList.toggle("dim", !!sc && !on[id]);
        });
        b.edges.forEach(function (e) {
          var hit = !!sc && !!onEdge[e.from + ">" + e.to];
          e.el.classList.toggle("on", hit);
          e.el.classList.toggle("dim", !!sc && !hit);
          e.el.firstChild.setAttribute("marker-end", "url(#arrow-" + (hit ? "on-" : "") + f.id + ")");
        });
        Array.prototype.forEach.call(scenarioBar.querySelectorAll("button"), function (btn) {
          btn.setAttribute("aria-pressed", String((btn.getAttribute("data-id") || "") === (self.state.scenario || "")));
        });
      };
      self.showFlow = function (fid) {
        var f = flows.filter(function (x) { return x.id === fid; })[0] || flows[0];
        if (self.state.flow !== f.id || !holder.firstChild) self.state.scenario = null;
        self.state.flow = f.id;
        flows.forEach(function (x) { pickEls[x.id].setAttribute("aria-pressed", String(x.id === f.id)); });
        title.textContent = f.title;
        intro.textContent = f.intro;
        if (!built[f.id]) built[f.id] = buildSvg(f, self.pick);
        EX.clear(holder).appendChild(built[f.id].svg);
        EX.clear(scenarioBar);
        scenarioBar.appendChild(h("span", { class: "muted small" }, "Path: "));
        [{ id: "", label: "All paths" }].concat(f.scenarios).forEach(function (sc) {
          scenarioBar.appendChild(h("button", { type: "button", class: "chip", "data-id": sc.id, "aria-pressed": "false",
            onclick: function () { self.state.scenario = sc.id || null; self.apply(); } }, sc.label));
        });
        self.apply();
      };
      root.appendChild(EX.frag(
        h("h2", null, "Flows"),
        h("p", { class: "lead" }, !EX.isDev() ? EX.model.user.lead.flows : "Every step is tied to a line of the code."),
        picker, title, intro, scenarioBar, legend, split.root));
    },

    show: function (parts) {
      var tab = EX.tabs.flows, flows = flowList();
      var fid = flows.some(function (f) { return f.id === parts[0]; }) ? parts[0] : flows[0].id;
      if (tab.state.flow !== fid || !tab.holder.firstChild) tab.showFlow(fid);
      var f = flows.filter(function (x) { return x.id === fid; })[0], b = tab.diagrams[fid];
      Object.keys(b.nodes).forEach(function (id) { b.nodes[id].classList.remove("selected"); });
      var n = f.nodes.filter(function (x) { return x.id === parts[1]; })[0];
      if (!n) { tab.split.clear(); return; }
      b.nodes[n.id].classList.add("selected");
      tab.split.show(EX.isDev() ? detail(f, n) : userDetail(f, n), tab.holder);
      EX.highlight(null);
    }
  };
})();
