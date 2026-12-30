// Overview: what the page is, the five-step mental model, quick links. Developer mode adds the review list and
// which code the page was built from; End user mode shows the plain introduction and version note from model.user.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;

  var STEPS = [
    ["Discover", "A file is noticed: the startup scan walks the configured folders, the watcher sees a new or changed file, or a media server webhook or a /batch request names it.", "flows"],
    ["Settle", "The watcher waits until the file stops changing, so a half-copied file is not probed or queued.", "flows"],
    ["Admit and skip checks", "Admission gates reject duplicates and files without audio, pick the language, then the skip checks decide whether a subtitle is still needed. The first check that fires wins.", "skip-rules"],
    ["Queue", "An accepted file becomes a job in a priority queue, saved to a file so it survives a restart.", "flows"],
    ["Worker and recheck", "A worker takes the job, looks once more for a subtitle that appeared while it waited, then transcribes or translates.", "skip-rules/recheck"]
  ];

  EX.tabs.overview = {
    build: function (root) {
      var m = EX.model.meta, review = EX.model.review, dev = EX.isDev(), user = EX.model.user;
      var model = h("ol", { class: "model" }, STEPS.map(function (s) {
        var to = s[2].split("/");
        return h("li", null, h("div", null, h("strong", null, s[0] + ". "), s[1] + " ", h("a", { href: EX.hash(to[0], to[1]) }, to[0] === "flows" ? "Flows" : "Skip rules")));
      }));
      var links = h("div", { class: "grid" },
        card("Why was my file skipped?", "Every rule, in the order Subgen applies it.", "skip-rules", "Skip rules"),
        card("What does a setting do?", "Each environment variable, its default and its effect.", "settings", "Settings"),
        card("How does a file move through Subgen?", "Startup, the watcher and the queue.", "flows", "Flows"),
        card("Check one real file", "What a running Subgen would do with one path.", "check-a-file", "Check a real file"));
      function card(title, text, tab, label) {
        return h("div", { class: "card" }, h("h3", null, title), h("p", { class: "muted" }, text), h("a", { href: EX.hash(tab) }, label));
      }
      var reviewBox = null;
      if (dev && review.length) {
        reviewBox = h("section", { class: "card", "aria-labelledby": "review-h" },
          h("h3", { id: "review-h" }, "Needs review (" + review.length + ")"),
          h("p", { class: "muted" }, "The code and the written text disagree for these items, so the text may be out of date."),
          h("ul", null, review.map(function (f) {
            var link = null;
            if (f.item.length && f.item[0] === "flow") link = EX.hash("flows", f.item[1].split(":"));
            else if (f.item.length && f.item[0] === "faq") link = EX.hash("faq", f.item[1]);
            else if (f.item.length && f.item[0] === "sim") link = EX.hash("simulator");
            else if (f.item.length && f.item[0] === "check-a-file") link = EX.hash("check-a-file");
            else if (f.item.length) link = EX.hash("skip-rules", f.item[0] === "check" ? f.item[1] : f.item[0] === "recheck" ? "recheck" : EX.gateKey(f.item[1]));
            return h("li", null, link ? h("a", { href: link }, f.title) : f.title,
              h("span", { class: "muted small" }, " (" + f.category + ", " + f.name + ")"));
          })));
      }
      if (!dev) {
        root.appendChild(EX.frag(
          h("p", { class: "prose" }, EX.plain(user.overview.intro)),
          h("h3", null, "How a file moves through Subgen"),
          model,
          links,
          user.overview.version_note ? h("div", { class: "note prose" }, h("p", null, EX.plain(user.overview.version_note))) : null));
        return;
      }
      root.appendChild(EX.frag(
        h("p", { class: "prose" }, "Settings, defaults, skip rules and code links are read from the Subgen source at build time. Descriptions come from the README and spec.toml."),
        h("h3", null, "How a file moves through Subgen"),
        model,
        links,
        reviewBox,
        h("h3", null, "Build details"),
        h("dl", { class: "facts" },
          h("dt", null, "File"), h("dd", null, h("code", null, m.subgen_file)),
          h("dt", null, "sha256"), h("dd", null, h("code", null, m.sha256)),
          h("dt", null, "Source links"), h("dd", null, h("code", null, m.ref), " of ", h("a", { href: m.repo_url, target: "_blank", rel: "noopener" }, m.repo_url)),
          h("dt", null, "Build it yourself"), h("dd", null, h("code", null, m.build_command))),
        h("div", { class: "note prose" },
          h("p", null, "The published page is built from the ", h("code", null, m.ref), " ref shown above, so it can differ from your version. To compare, build it from your own copy."))));
    }
  };
})();
