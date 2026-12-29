// Tabs whose content arrives in a later change show a short note.
(function () {
  "use strict";
  var EX = window.EX, h = EX.h;
  [["flows", "Flows"], ["simulator", "Simulator"], ["check-a-file", "Check a real file"], ["faq", "FAQ"]].forEach(function (t) {
    EX.tabs[t[0]] = {
      build: function (root) {
        root.appendChild(EX.frag(h("h2", null, t[1]),
          h("p", { class: "placeholder lead" }, "Coming in a later PR. This tab is part of the explorer's design and is not in this change.")));
      }
    };
  });
})();
