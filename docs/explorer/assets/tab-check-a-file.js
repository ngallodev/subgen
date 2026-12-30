// Check a real file: how to ask a running Subgen about one path (GET /explain). The text and the example response
// are hand-written in spec.toml; the build checks that the example is valid JSON and shows every field explained.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;

  function copyBlock(text, label) {
    var status = h("span", { class: "muted small", role: "status" });
    var btn = h("button", { type: "button", class: "btn small", onclick: function () {
      function done(ok) { status.textContent = ok ? "Copied" : "Select the text and copy it"; setTimeout(function () { status.textContent = ""; }, 2000); }
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
      else done(false);
    } }, "Copy");
    return h("div", { class: "copybox" }, h("div", { class: "copybar" }, h("span", { class: "copy-label small muted" }, label), btn, status),
      h("pre", { class: "code" }, h("code", null, text)));
  }

  EX.tabs["check-a-file"] = {
    entries: function (model) {
      var c = EX.isDev() ? model.check_a_file : model.user.check_a_file;
      if (!c) return [];
      return [{ kind: "page", label: "/explain", sub: "check a real file", key: "", hay: ["explain", "check a real file", "api key", "force command", c.intro].join(" ").toLowerCase() }]
        .concat(c.fields.map(function (f) { return { kind: "response field", label: f.name, sub: "/explain", key: "", hay: (f.name + " " + f.text).toLowerCase(), plain: true }; }));
    },
    build: function (root) {
      var dev = EX.isDev(), c = dev ? EX.model.check_a_file : EX.model.user.check_a_file;
      if (!c) { root.appendChild(h("p", null, "No content in this build.")); return; }
      function prose(text) { return dev ? EX.rich(text) : EX.plain(text); }
      function lead() { return dev ? EX.rich(c.intro) : EX.plain(EX.model.user.lead["check-a-file"]); }
      var fields = h("dl", { class: "fields" });
      c.fields.forEach(function (f) { fields.appendChild(h("dt", null, h("code", null, f.name))); fields.appendChild(h("dd", { class: "prose" }, prose(f.text))); });
      root.appendChild(EX.frag(
        h("h2", null, c.title),
        h("p", { class: "lead prose" }, lead()),
        h("div", { class: "note prose" }, prose(c.requires)),
        h("h3", null, "1. Set an API key"),
        h("p", { class: "prose" }, prose(c.key_intro)),
        h("ol", { class: "prose" }, c.key_steps.map(function (s) { return h("li", null, prose(s)); })),
        copyBlock(c.key_command, "Run on the Docker host"),
        copyBlock(c.compose, "docker-compose.yml"),
        h("h3", null, "2. Ask about a file"),
        h("p", { class: "prose" }, prose(c.response_intro)),
        copyBlock(c.curl, "curl (Linux, macOS, WSL)"),
        copyBlock(c.powershell, "PowerShell"),
        h("h3", null, "3. Read the answer"),
        copyBlock(c.response, "Example response"),
        fields,
        h("h3", null, "Errors"),
        h("p", { class: "prose" }, c.errors_intro),
        h("dl", { class: "fields" }, c.errors.map(function (e) { return [h("dt", null, h("code", null, e.code)), h("dd", { class: "prose" }, prose(e.text))]; }).reduce(function (a, b) { return a.concat(b); }, [])),
        h("h3", null, "In the browser"),
        h("p", { class: "prose" }, prose(c.ui_note)),
        h("p", { class: "prose muted" }, "The ", h("a", { href: EX.hash("simulator") }, "Simulator"), " models the rules without a running Subgen.")));
    }
  };
})();
