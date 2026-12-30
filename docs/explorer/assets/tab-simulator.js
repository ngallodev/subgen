// Simulator: describe your settings and one file, see which step decides. A what-if model of the skip rules
// (checks.js); the exact answer for a real file comes from the "Check a real file" tab.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;
  var NAMING = ["ISO_639_1", "ISO_639_2_T", "ISO_639_2_B", "NAME", "NATIVE"];
  var EXTENSIONS = [[".mkv", "video"], [".mp4", "video"], [".avi", "video"], [".mp3", "audio"], [".flac", "audio"], [".txt", "not media"]];
  var STATUS = { passed: ["Passed", "st-pass"], decided: ["Decided here", "st-skip"], "not-reached": ["Not reached", "st-none"] };

  function dataOf() {
    var sim = EX.model.sim;
    return { languages: sim.languages, video_extensions: sim.video_extensions, audio_extensions: sim.audio_extensions, subtitle_extensions: sim.subtitle_extensions };
  }

  function defaults() {
    var out = {};
    EX.model.sim.settings.forEach(function (s) { out[s.name] = s.default; });
    return out;
  }

  function freshState() {
    return { settings: defaults(), name: "movie", ext: ".mkv", audio: [{ lang: "eng", def: true }], subs: [], sidecars: [], lrc: false, later: [] };
  }

  var PRESETS = [
    { label: "Nothing to skip", make: function (s) { return s; } },
    { label: "A sidecar .srt sits next to it", make: function (s) { s.sidecars = ["movie.eng.srt"]; return s; } },
    { label: "Embedded English subtitles", make: function (s) { s.subs = [{ lang: "eng", forced: false }]; return s; } },
    { label: "Only a forced English subtitle", make: function (s) { s.subs = [{ lang: "eng", forced: true }]; return s; } },
    { label: "Audio language is unknown", make: function (s) { s.audio = [{ lang: "", def: true }]; s.settings.SKIP_UNKNOWN_LANGUAGE = true; return s; } },
    { label: "Japanese audio, only English wanted", make: function (s) {
      s.audio = [{ lang: "jpn", def: true }]; s.settings.LIMIT_TO_PREFERRED_AUDIO_LANGUAGE = true; return s; } },
    { label: "Audio file with an .lrc", make: function (s) { s.ext = ".mp3"; s.lrc = true; s.settings.LRC_FOR_AUDIO_FILES = true; return s; } },
    { label: "Subtitle appears while it waits", make: function (s) { s.later = ["movie.eng.srt"]; return s; } }
  ];

  function langSelect(value, onchange, withNone) {
    var sel = h("select", { "aria-label": "Language", onchange: function () { onchange(sel.value); } });
    if (withNone) sel.appendChild(h("option", { value: "" }, "(no language tag)"));
    EX.model.sim.languages.forEach(function (r) { sel.appendChild(h("option", { value: r[2] }, r[4] + " (" + r[2] + ")")); });
    sel.appendChild(h("option", { value: "xyz" }, "Unrecognised tag (xyz)"));
    sel.value = value === null || value === undefined ? "" : value;
    return sel;
  }

  function fileFor(st) {
    return {
      name: st.name + st.ext,
      audio: st.audio.map(function (a) { return { lang: a.lang === "" ? null : a.lang, default: !!a.def, codec: "aac" }; }),
      subs: st.subs.map(function (x) { return { lang: x.lang === "" ? null : x.lang, forced: !!x.forced }; }),
      sidecars: st.sidecars.filter(function (n) { return n.trim() !== ""; }),
      lrc: st.lrc
    };
  }

  function evaluate(st) {
    var later = { sidecars: st.later.filter(function (n) { return n.trim() !== ""; }), lrc: false };
    return window.Checks.evaluate({ settings: st.settings, file: fileFor(st), forceLanguage: "", alreadyQueued: false, later: later });
  }

  function verdict(r, st) {
    var card = h("div", { class: "card verdict", role: "status", "aria-live": "polite" });
    var mode = String(st.settings.TRANSCRIBE_OR_TRANSLATE || "transcribe");
    if (r.outcome === "skipped") {
      card.appendChild(h("h3", { class: "st-skip" }, "Skipped"));
      card.appendChild(h("p", null, "Check " + r.checkId + " decides: " + r.message));
    } else if (r.outcome === "rejected") {
      var why = r.steps.filter(function (s) { return s.status === "decided"; })[0];
      card.appendChild(h("h3", { class: "st-none" }, "Not processed"));
      var gate = EX.isDev() ? r.rejectedBy : (EX.model.user.skip.steps.filter(function (s) { return s.key === EX.gateKey(r.rejectedBy); })[0] || {}).title;
      card.appendChild(h("p", null, "Rejected at the admission gate " + gate + ": " + (why && why.why[0] ? why.why[0] : "")));
    } else {
      card.appendChild(h("h3", { class: "st-pass" }, r.outcome === "queued-detect" ? "Queued, language detection first" : "Queued"));
      card.appendChild(h("p", null, r.outcome === "queued-detect"
        ? "No check fired. The language is unknown, so a detection job runs first and the file is then queued for " + mode + "."
        : "No check fired. The file is queued to " + mode + (r.languageName ? " from " + r.languageName : "") + "; the subtitle would be written as " + r.expectedOutput + "."));
      if (r.recheck) card.appendChild(h("p", { class: "muted" }, r.recheck.skips
        ? "When a worker takes the job, the recheck would skip it: " + (r.recheck.message || r.recheck.why[0])
        : "When a worker takes the job, the recheck finds nothing new and it is transcribed."));
    }
    return card;
  }

  function statusChip(status, stale) {
    var s = STATUS[status];
    return h("span", { class: "status " + s[1] }, s[0], stale ? h("span", { class: "st-stale" }, ", may be out of date") : null);
  }

  function stepper(r) {
    var dev = EX.isDev(), skip = dev ? EX.model.skip : EX.model.user.skip, stale = EX.model.sim.stale;
    var gate = {}, check = {};
    r.steps.forEach(function (s) { gate[s.id] = s; });
    (r.skipSteps || []).forEach(function (s) { check[s.id] = s; });
    var list = h("ol", { class: "stepper" });
    var stages = {};
    skip.stages.forEach(function (st) {
      var li = h("li", { class: "stage" }, h("h3", null, st.title));
      stages[st.id] = li; list.appendChild(li);
    });
    var last = {}, n = 0;
    skip.steps.forEach(function (s) {
      var res, key, staleKey;
      if (s.kind === "group") { res = null; }
      else if (s.kind === "gate") { res = gate[s.ident] || null; staleKey = "gate:" + s.ident; }
      else if (s.kind === "check") { res = check[s.ident] || (r.skipSteps ? null : { status: "not-reached", why: [] }); staleKey = "check:" + s.ident; }
      else if (s.kind === "queue") {
        var detect = gate.detect_language;
        var qs = r.outcome === "queued" || r.outcome === "queued-detect" ? "passed" : "not-reached";
        res = { status: qs, why: detect && detect.why ? detect.why : [] };
        staleKey = "gate:detect_language";
      } else {
        res = { status: r.recheck ? (r.recheck.skips ? "decided" : "passed") : "not-reached", why: r.recheck ? r.recheck.why : [], message: r.recheck && r.recheck.message };
        staleKey = "recheck";
      }
      var anchor = last[s.stage] || stages[s.stage], li;
      if (s.kind === "group") {
        li = h("li", { class: "group-label" }, s.ident + ". " + s.title);
      } else {
        n++;
        var isStale = !!stale[staleKey];
        if (!res) res = { status: "not-reached", why: [] };
        var body = h("div", { class: "why" });
        if (res.status === "not-reached") body.appendChild(h("p", { class: "muted" }, "An earlier step decided, so this one was not reached."));
        else {
          if (res.why && res.why.length) body.appendChild(h("ul", null, res.why.map(function (w) { return h("li", null, w); })));
          if (res.message) body.appendChild(h("p", null, h("code", null, res.message)));
        }
        if (isStale) body.appendChild(h("p", { class: "stale-text" }, stale[staleKey]));
        body.appendChild(h("p", { class: "small" }, h("a", { href: EX.hash("skip-rules", s.key) }, dev ? "How this step works in the code" : "How this step works")));
        var title = dev ? (s.kind === "check" ? "Check " + s.ident : s.kind === "gate" ? "Gate: " + s.ident : s.kind === "queue" ? "Queue" : "Recheck: after waiting in the queue")
          : s.kind === "check" ? "Check " + s.ident : s.title;
        var det = h("details", { class: "why-details" },
          h("summary", null, h("span", { class: "step-title" }, title), " ", statusChip(res.status, isStale), dev || s.kind === "check" ? h("span", { class: "step-sub" }, s.title) : null), body);
        if (res.status === "decided") det.open = true;
        li = h("li", { class: "step sim-" + res.status + (isStale ? " stale" : "") },
          h("span", { class: "marker", "aria-hidden": "true" }, s.kind === "check" ? s.ident : s.kind === "queue" ? "Q" : s.kind === "recheck" ? "R" : n),
          det);
      }
      anchor.parentNode.insertBefore(li, anchor.nextSibling);
      last[s.stage] = li;
    });
    return list;
  }

  EX.tabs.simulator = {
    entries: function () { return []; },

    build: function (root) {
      window.Checks.init(dataOf());
      var self = this, st = freshState(), dev = EX.isDev();
      self.state = st;
      var results = h("div", { class: "sim-results" });
      var expected = h("p", { class: "muted small" });
      var form = h("div", { class: "sim-form" });

      function update() {
        var r = evaluate(st);
        EX.clear(results);
        results.appendChild(verdict(r, st));
        results.appendChild(stepper(r));
        expected.textContent = "Subgen would write: " + r.expectedOutput;
      }
      function rows(list, make, add, addLabel) {
        var box = h("div", { class: "rows" });
        list.forEach(function (item, i) {
          box.appendChild(h("div", { class: "row-line" }, make(item, i),
            h("button", { type: "button", class: "btn small", "aria-label": "Remove", onclick: function () { list.splice(i, 1); draw(); update(); } }, "Remove")));
        });
        box.appendChild(h("button", { type: "button", class: "btn small", onclick: function () { list.push(add()); draw(); update(); } }, addLabel));
        return box;
      }
      function group(title, children) {
        return h("fieldset", { class: "sim-group" }, h("legend", null, title), children);
      }
      function settingRow(s) {
        var control;
        if (s.name === "TRANSCRIBE_OR_TRANSLATE") {
          control = h("select", { onchange: function () { st.settings[s.name] = control.value; update(); } },
            ["transcribe", "translate"].map(function (o) { return h("option", { value: o }, o); }));
        } else if (s.name === "SUBTITLE_LANGUAGE_NAMING_TYPE") {
          control = h("select", { onchange: function () { st.settings[s.name] = control.value; update(); } },
            NAMING.map(function (o) { return h("option", { value: o }, o); }));
        } else if (s.kind === "bool") {
          control = h("input", { type: "checkbox", onchange: function () { st.settings[s.name] = control.checked; update(); } });
        } else {
          control = h("input", { type: "text", spellcheck: "false", oninput: function () { st.settings[s.name] = control.value; update(); } });
        }
        if (s.kind === "bool" && control.tagName === "INPUT") control.checked = !!st.settings[s.name];
        else control.value = st.settings[s.name];
        var id = "sim-set-" + s.name;
        control.id = id;
        return h("div", { class: "set-row" + (control.tagName === "INPUT" && control.type === "text" ? " stacked" : ""), title: s.description }, h("label", { for: id }, h("code", null, s.name)), control);
      }

      function draw() {
        EX.clear(form);
        var presetBox = h("div", { class: "chips", role: "group", "aria-label": "Examples" }, PRESETS.map(function (p) {
          return h("button", { type: "button", class: "chip", onclick: function () {
            var fresh = p.make(freshState());
            Object.keys(fresh).forEach(function (k) { st[k] = fresh[k]; });
            draw(); update();
          } }, p.label);
        }));
        var extSel = h("select", { "aria-label": "Extension", onchange: function () { st.ext = extSel.value; update(); } },
          EXTENSIONS.map(function (e) { return h("option", { value: e[0] }, e[0] + " (" + e[1] + ")"); }));
        extSel.value = st.ext;
        var nameIn = h("input", { type: "text", spellcheck: "false", "aria-label": "File name without extension", oninput: function () { st.name = nameIn.value || "movie"; update(); } });
        nameIn.value = st.name;
        var lrc = h("input", { type: "checkbox", id: "sim-lrc", onchange: function () { st.lrc = lrc.checked; update(); } });
        lrc.checked = st.lrc;
        var modeSetting = EX.model.sim.settings.filter(function (s) { return s.name === "TRANSCRIBE_OR_TRANSLATE"; })[0];
        var fileGroup = group("The file", [
          h("div", { class: "set-row" }, h("label", null, "Name"), nameIn, extSel),
          modeSetting ? settingRow(modeSetting) : null,
          h("p", { class: "sim-sub" }, "Audio tracks"),
          rows(st.audio, function (a) {
            var def = h("input", { type: "checkbox", "aria-label": "Default track", onchange: function () { a.def = def.checked; update(); } });
            def.checked = !!a.def;
            return [langSelect(a.lang, function (v) { a.lang = v; update(); }, true), h("label", { class: "small" }, def, " default")];
          }, function () { return { lang: "eng", def: false }; }, "Add audio track"),
          h("p", { class: "sim-sub" }, "Embedded subtitles"),
          rows(st.subs, function (x) {
            var f = h("input", { type: "checkbox", "aria-label": "Forced", onchange: function () { x.forced = f.checked; update(); } });
            f.checked = !!x.forced;
            return [langSelect(x.lang, function (v) { x.lang = v; update(); }, true), h("label", { class: "small" }, f, " forced")];
          }, function () { return { lang: "eng", forced: false }; }, "Add subtitle stream"),
          h("p", { class: "sim-sub" }, "Sidecar files next to it (a folder level down: Subs/movie.eng.srt)"),
          rows(st.sidecars, function (name, i) {
            var inp = h("input", { type: "text", spellcheck: "false", placeholder: "movie.eng.srt", "aria-label": "Sidecar file name", oninput: function () { st.sidecars[i] = inp.value; update(); } });
            inp.value = name;
            return inp;
          }, function () { return ""; }, "Add sidecar file"),
          expected,
          h("div", { class: "set-row" }, h("label", { for: "sim-lrc" }, "An .lrc file is present"), lrc),
          h("p", { class: "sim-sub" }, "Appears while the job waits in the queue (optional, for the recheck)"),
          rows(st.later, function (name, i) {
            var inp = h("input", { type: "text", spellcheck: "false", placeholder: "movie.eng.srt", "aria-label": "Sidecar file that appears later", oninput: function () { st.later[i] = inp.value; update(); } });
            inp.value = name;
            return inp;
          }, function () { return ""; }, "Add a late sidecar file")
        ]);
        var settingsGroup = h("details", { class: "sim-group", open: true },
          h("summary", null, dev ? "Settings (code defaults, only the ones these steps read)" : "Settings (defaults, only the ones these steps read)"),
          h("button", { type: "button", class: "btn small", onclick: function () { st.settings = defaults(); draw(); update(); } }, dev ? "Reset to code defaults" : "Reset to defaults"),
          EX.model.sim.settings.filter(function (s) { return s.name !== "TRANSCRIBE_OR_TRANSLATE"; }).map(settingRow));
        form.appendChild(h("div", null, h("p", { class: "small muted" }, "Examples"), presetBox));
        form.appendChild(settingsGroup);
        form.appendChild(fileGroup);
      }

      var staleKeys = Object.keys(EX.model.sim.stale);
      var staleLabels = dev ? staleKeys.map(function (k) { return k.replace(":", " "); }) : staleKeys.map(function (k) {
        var key = k.indexOf("gate:") === 0 ? EX.gateKey(k.slice(5)) : k.indexOf("check:") === 0 ? k.slice(6) : k;
        var step = EX.model.user.skip.steps.filter(function (s) { return s.key === key; })[0];
        return step ? (step.kind === "check" ? "Check " + step.ident : step.title) : "";
      }).filter(Boolean);
      root.appendChild(EX.frag(
        h("h2", null, "Simulator"),
        h("p", { class: "lead" }, dev ? "Which step decides what happens to one file under these settings, with the values each step compared." : EX.model.user.lead.simulator),
        h("div", { class: "note prose" }, "A what-if model of the rules. For the exact answer for one real file, use ",
          h("a", { href: EX.hash("check-a-file") }, "Check a real file"), "."),
        staleKeys.length ? h("div", { class: "note stale prose" }, h("strong", null, "Some steps may be out of date. "),
          "The code changed since the model of " + staleLabels.join(", ") + " was written, so treat the answer with care.") : null,
        h("div", { class: "sim" }, h("section", { "aria-label": "Your setup" }, h("h3", null, "Your setup"), form),
          h("section", { "aria-label": "Result" }, h("h3", null, "Result"), results))));
      draw();
      update();
    }
  };
})();
