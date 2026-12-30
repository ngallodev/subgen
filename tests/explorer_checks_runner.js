// Runs docs/explorer/assets/checks.js on a list of scenarios and prints the results as JSON.
// Usage: node tests/explorer_checks_runner.js <checks.js> <input.json>
// input.json: {"data": {languages, video_extensions, audio_extensions, subtitle_extensions}, "scenarios": [...]}
"use strict";
const fs = require("fs");
const path = require("path");

const checks = require(path.resolve(process.argv[2]));
const input = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
checks.init(input.data);

const out = {};
for (const sc of input.scenarios) {
  try {
    const r = checks.evaluate({
      settings: sc.settings,
      file: sc.file,
      forceLanguage: sc.force || "",
      alreadyQueued: !!sc.queued,
      later: sc.later || null,
    });
    const used = r.steps.filter((s) => s.status !== "not-reached").map((s) => "gate:" + s.id);
    (r.skipSteps || []).filter((s) => s.status !== "not-reached").forEach((s) => used.push("check:" + s.id));
    if (r.recheck) used.push("recheck");
    out[sc.id] = {
      outcome: r.outcome, rejectedBy: r.rejectedBy, checkId: r.checkId,
      message: r.skipped ? r.message : null, language: r.language, used: used,
      recheck: r.recheck ? { skips: r.recheck.skips, message: r.recheck.message } : null,
    };
  } catch (e) {
    out[sc.id] = { error: String((e && e.stack) || e) };
  }
}
process.stdout.write(JSON.stringify(out));
