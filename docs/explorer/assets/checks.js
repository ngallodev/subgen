/*
 * The "what if" model of the skip rules, used by the Simulator tab.
 *
 * Each function mirrors one block of subgen.py and names the function it follows. It is a model, not the code:
 * the exact answer for a real file comes from GET /explain on a running Subgen, and tests/test_explorer_parity.py
 * runs this file next to the real admission path on real media. Change a function here only after reading the
 * Python it mirrors, then update the fingerprint next to it.
 *
 * The three marked blocks below list every mirrored step with the fingerprint it was written against. The build
 * compares them with the fingerprints it extracts from subgen.py. If one differs, the simulator marks that step
 * "may be out of date" and the parity test skips scenarios that depend on it; nothing else fails.
 *
 * Language data (language_code.py) and the extension lists (subgen.py) are not written here: init() receives them.
 */
(function (root) {
  "use strict";

  let LANGS = [];            // [name, iso_639_1, iso_639_2_t, iso_639_2_b, name_en, name_native]
  let VIDEO_EXT = [];
  let AUDIO_EXT = [];
  let SUBTITLE_EXT = [];     // subgen.py _SUBTITLE_EXTENSIONS: the directory listing keeps only these

  function init(data) {
    LANGS = data.languages;
    VIDEO_EXT = data.video_extensions;
    AUDIO_EXT = data.audio_extensions;
    SUBTITLE_EXT = data.subtitle_extensions;
  }

  // ---- language_code.py: LanguageCode -------------------------------------
  const NONE = Object.freeze({ key: "NONE", iso1: null, t: null, b: null, en: null, native: null });

  function lang(row) {
    return { key: row[0], iso1: row[1], t: row[2], b: row[3], en: row[4], native: row[5] };
  }
  // LanguageCode.__eq__ between two LanguageCode values: iso_639_1 equal (NONE == NONE).
  function eq(a, b) { return a.iso1 === b.iso1; }
  // LanguageCode.__bool__
  function truthy(l) { return l.iso1 !== null; }
  // `x in list` for a list of LanguageCode
  function inList(l, list) { return list.some(function (o) { return eq(l, o); }); }
  // LanguageCode.to_name(): the English name (NONE has none)
  function toName(l) { return l.en; }
  function label(l) { return truthy(l) ? l.en : "no language"; }

  // LanguageCode.from_string: ISO 639-1, 639-2/T, 639-2/B, English name or native name, first match in file order.
  function fromString(value) {
    if (typeof value !== "string") return NONE;
    const v = value.trim().toLowerCase();
    if (v === "") return NONE;
    for (const row of LANGS) {
      if (v === row[1] || v === row[2] || v === row[3] || v === row[4].toLowerCase() || v === row[5].toLowerCase()) {
        return lang(row);
      }
    }
    return NONE;
  }

  // LanguageCode.from_iso_639_2: only the 3-letter codes (T or B form), as ffprobe tags carry them.
  function fromIso6392(code) {
    if (typeof code !== "string") return NONE;
    const v = code.trim().toLowerCase();
    if (v === "") return NONE;
    for (const row of LANGS) {
      if (row[2] === v || row[3] === v) return lang(row);
    }
    return NONE;
  }

  // ---- settings: the module globals of subgen.py, built from env-style values ------
  // `Name1|Name2` lists: LanguageCode.from_string(code) for code in value.split("|")
  function langList(value) {
    return String(value === undefined || value === null ? "" : value).split("|").map(fromString);
  }
  // SKIP_* lists are only built when the variable is non-empty, otherwise [].
  function langListIfSet(value) { return value ? langList(value) : []; }

  function parseSettings(env) {
    return {
      translate: String(env.TRANSCRIBE_OR_TRANSLATE || "transcribe").toLowerCase() === "translate",
      lrcForAudioFiles: !!env.LRC_FOR_AUDIO_FILES,
      skipUnknownLanguage: !!env.SKIP_UNKNOWN_LANGUAGE,
      skipIfNoLangButSubs: !!env.SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST,
      limitToPreferred: !!env.LIMIT_TO_PREFERRED_AUDIO_LANGUAGE,
      preferred: langList(env.PREFERRED_AUDIO_LANGUAGES),
      skipAudio: langListIfSet(env.SKIP_IF_AUDIO_LANGUAGES),
      skipIfTargetExists: !!env.SKIP_IF_TARGET_SUBTITLES_EXIST,
      subtitleLanguageName: String(env.SUBTITLE_LANGUAGE_NAME || ""),
      onlySubgen: !!env.SKIP_ONLY_SUBGEN_SUBTITLES,
      ignoreForced: !!env.IGNORE_FORCED_SUBTITLES,
      skipInternalLang: fromString(env.SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE || ""),
      skipSubLangs: langListIfSet(env.SKIP_SUBTITLE_LANGUAGES),
      skipIfExternal: !!env.SKIP_IF_EXTERNAL_SUBTITLES_EXIST,
      showSubgen: !!env.SHOW_IN_SUBNAME_SUBGEN,
      showModel: !!env.SHOW_IN_SUBNAME_MODEL,
      whisperModel: String(env.WHISPER_MODEL || ""),
      namingType: String(env.SUBTITLE_LANGUAGE_NAMING_TYPE || ""),
      forceDetectedTo: fromString(env.FORCE_DETECTED_LANGUAGE_TO || ""),
      detectLanguage: !!env.SHOULD_WHISPER_DETECT_AUDIO_LANGUAGE,
    };
  }

  // ---- os.path helpers ----------------------------------------------------
  // os.path.splitext on a base name: a leading dot does not start an extension.
  function splitext(name) {
    const i = name.lastIndexOf(".");
    if (i <= 0 || /^\.+$/.test(name.slice(0, i))) return [name, ""];
    return [name.slice(0, i), name.slice(i)];
  }
  function endsWithAny(name, list) { return list.some(function (e) { return name.endsWith(e); }); }
  function yesNo(v) { return v ? "yes" : "no"; }
  function onOff(v) { return v ? "on" : "off"; }
  function names(list) { return list.length ? list.map(label).join(", ") : "none"; }

  // ---- file facts -----------------------------------------------------------
  // file = { name, audio: [{lang, codec, default, commentary}], subs: [{lang|null, forced}], sidecars: [..], lrc }
  // sidecars are names in the video's folder, or "Subdir/name" for one folder level below it.

  // get_audio_tracks: language from the ffprobe tag via from_iso_639_2 ("Unknown" when absent).
  function audioTracks(file) {
    return file.audio.map(function (t) {
      return { language: fromIso6392(t.lang === null || t.lang === undefined ? "Unknown" : t.lang),
               default: !!t.default, commentary: !!t.commentary, codec: t.codec };
    });
  }
  // get_audio_languages
  function audioLanguages(file) { return audioTracks(file).map(function (t) { return t.language; }); }

  // get_subtitle_languages: forced streams are left out when ignore_forced_subtitles is on.
  function subtitleLanguages(s, file) {
    const out = [];
    for (const st of file.subs) {
      if (s.ignoreForced && st.forced) continue;
      out.push(st.lang ? fromIso6392(st.lang) : NONE);
    }
    return out;
  }

  // has_internal_subtitle_in_language
  function hasInternalSubtitleInLanguage(s, file, target) {
    for (const st of file.subs) {
      if (st.lang !== null && st.lang !== undefined) {
        if (s.ignoreForced && st.forced) continue;
        if (eq(fromString(st.lang.toLowerCase()), target)) return true;
      }
    }
    return false;
  }

  // _read_subtitle_dir: names of every file in the video's folder that the listing keeps: subtitle extensions only (case-sensitive).
  function folderListing(file) {
    const stem = splitext(file.name)[0];
    const names = file.sidecars.slice();
    if (file.lrc) names.push(stem + ".lrc");  // write_lrc output; ".lrc" is itself a subtitle extension
    const files = [], subdirs = {};
    for (const n of names) {
      const slash = n.indexOf("/");
      if (slash < 0) {
        if (endsWithAny(n, SUBTITLE_EXT)) files.push(n);
      } else {
        const dir = n.slice(0, slash), rest = n.slice(slash + 1);
        if (!subdirs[dir]) subdirs[dir] = [];
        if (rest.indexOf("/") < 0 && endsWithAny(rest, SUBTITLE_EXT)) subdirs[dir].push(rest);
      }
    }
    return { files: files, subdirs: subdirs };
  }

  // is_valid_subtitle_language
  function isValidSubtitleLanguage(parts, target) {
    return parts.some(function (p) { return eq(fromString(p), target); });
  }

  // one directory's worth of has_external_subtitle_in_language; returns the matching file name or null
  function matchInFolder(s, files, videoName, target, onlySubgen) {
    for (const fileName of files) {
      const subtitleName = splitext(fileName)[0];
      // the subtitle must belong to this video: the exact stem, or the stem followed by a dot
      if (subtitleName !== videoName && !subtitleName.startsWith(videoName + ".")) continue;
      const parts = subtitleName.slice(videoName.length).replace(/^\.+/, "").split(".");
      // forced subtitles do not count as full coverage
      if (s.ignoreForced && parts.some(function (p) { return p.toLowerCase() === "forced"; })) continue;
      const hasSubgen = parts.indexOf("subgen") >= 0;
      if (!truthy(target)) {   // target == LanguageCode.NONE
        if (onlySubgen) {
          if (hasSubgen) return fileName;
          continue;
        }
        return fileName;
      }
      if (isValidSubtitleLanguage(parts, target)) {
        if (onlySubgen && !hasSubgen) continue;
        return fileName;
      }
    }
    return null;
  }

  // has_external_subtitle_in_language (recursion = one level of subfolders); returns the matching name or null
  function externalSubtitleMatch(s, file, target, recursion, onlySubgen) {
    const videoName = splitext(file.name)[0];
    const listing = folderListing(file);
    const here = matchInFolder(s, listing.files, videoName, target, onlySubgen);
    if (here) return here;
    if (recursion) {
      for (const dir of Object.keys(listing.subdirs).sort()) {
        const m = matchInFolder(s, listing.subdirs[dir], videoName, target, onlySubgen);
        if (m) return dir + "/" + m;
      }
    }
    return null;
  }
  function hasExternalSubtitleInLanguage(s, file, target, recursion, onlySubgen) {
    return externalSubtitleMatch(s, file, target, recursion, onlySubgen) !== null;
  }

  // subtitle_exists_in_language
  function subtitleExistsInLanguage(s, file, target) {
    const internal = (!s.onlySubgen) && hasInternalSubtitleInLanguage(s, file, target);
    const external = hasExternalSubtitleInLanguage(s, file, target, true, s.onlySubgen);
    return internal || external;
  }

  // define_subtitle_language_naming
  function defineSubtitleLanguageNaming(s, language) {
    if (s.subtitleLanguageName) return s.subtitleLanguageName;
    if (s.translate) language = fromString("eng");  // LanguageCode.ENGLISH
    let v;
    switch (s.namingType) {
      case "ISO_639_1": v = language.iso1; break;
      case "ISO_639_2_T": v = language.t; break;
      case "ISO_639_2_B": v = language.b; break;
      case "NAME": v = language.en; break;
      case "NATIVE": v = language.native; break;
      default: v = language.en;
    }
    return v === null ? "None" : v;  // an f-string prints None for LanguageCode.NONE
  }

  // name_subtitle: base name of the file subgen would write
  function nameSubtitle(s, file, language) {
    const subgenPart = s.showSubgen ? ".subgen" : "";
    const modelPart = s.showModel ? "." + s.whisperModel : "";
    return splitext(file.name)[0] + subgenPart + modelPart + "." + defineSubtitleLanguageNaming(s, language) + ".srt";
  }

  function namedOutputIsValid(s) {
    return !!s.subtitleLanguageName && truthy(fromString(s.subtitleLanguageName));
  }

  // ---- _target_subtitle_exists: check 4 of should_skip_file, and the recheck when a job is dequeued ----
  // Returns { hit, message, why }.
  function targetSubtitleExists(s, file, target) {
    const base = file.name;
    const why = [];
    const namedOutputConfigured = namedOutputIsValid(s);
    if (!(!truthy(target) && namedOutputConfigured)) {
      const internal = (!s.onlySubgen) && hasInternalSubtitleInLanguage(s, file, target);
      const external = externalSubtitleMatch(s, file, target, true, s.onlySubgen);
      why.push("Looking for a subtitle in " + label(target) + (s.onlySubgen ? " that Subgen wrote (SKIP_ONLY_SUBGEN_SUBTITLES is on, so embedded streams do not count)" : "") +
        ": embedded " + (s.onlySubgen ? "ignored" : internal ? "found" : "none") + ", sidecar " + (external ? external : "none") + ".");
      if (internal || external) {
        if (!truthy(target)) {
          return { hit: true, why: why, message: "Skipping " + base + ": Subtitles already exist and audio language could not be detected from file metadata." };
        }
        return { hit: true, why: why, message: "Skipping " + base + ": Subtitles already exist in " + toName(target) + "." };
      }
    } else {
      why.push("The language is unknown but SUBTITLE_LANGUAGE_NAME names the output, so only that name is looked for.");
    }
    if (namedOutputConfigured) {
      const externalLang = fromString(s.subtitleLanguageName);
      const m = externalSubtitleMatch(s, file, externalLang, true, s.onlySubgen);
      why.push("Looking for a sidecar in the custom language '" + s.subtitleLanguageName + "': " + (m || "none") + ".");
      if (m) return { hit: true, why: why, message: "Skipping " + base + ": Subtitles already exist in custom name '" + s.subtitleLanguageName + "'." };
    }
    const expected = nameSubtitle(s, file, target);
    // os.path.exists(expected_output): any file of that name in the video's own folder
    const present = file.sidecars.filter(function (n) { return n.indexOf("/") < 0; })
      .concat(file.lrc ? [splitext(file.name)[0] + ".lrc"] : []);
    const exists = present.indexOf(expected) >= 0;
    why.push("The file Subgen would write is " + expected + ": " + (exists ? "it exists" : "not there") + ".");
    if (exists) return { hit: true, why: why, message: "Skipping " + base + ": Generated subtitle '" + expected + "' already exists." };
    return { hit: false, why: why, message: null };
  }

  // ---- skip checks: should_skip_file ----------------------------------------
  // ctx = { s, file, target, audioLangs, base }. A check returns { fire, message, why }.

  /* explorer:checks:begin */
  const CHECKS = {
    "1": { run: check1, fingerprint: "sha256:af6f31c3ad1f03d1c402a194f1ddcfff88cd3c11f3c364ddae1ff3afb8bcbd4b" },
    "2": { run: check2, fingerprint: "sha256:cb8f6271cc7219c8a2eec09281de8e7459a1fd50dca889396edc8c6e366ffbab" },
    "3": { run: check3, fingerprint: "sha256:9070f8cbc3aebd70c63468d6ed5dea9a24fcd739eef095867f36380675d04e76" },
    "3a": { run: check3a, fingerprint: "sha256:ac6ea34dffaaa4b8dd68c7d5c3e48d5e138fee1123f51d3e1abfebc9789ec1f4" },
    "3b": { run: check3b, fingerprint: "sha256:5a901bb31bca5e190b0f2e4a29c0644b07df8de1dd28665cead5b2afd1d20573" },
    "4": { run: check4, fingerprint: "sha256:34ca36c38dd22b7f46671c6da7d823010dc6089145083da8bfc651576a17337e" },
    "5a": { run: check5a, fingerprint: "sha256:304353b62a0497e910a8e03879e9ce9672200ca0bf5de3030e716a827963a303" },
    "5b": { run: check5b, fingerprint: "sha256:b60016fb04619a86eb0f2c2f06d8792d27147f2a51fb5c904c29ced4ef1c2142" },
    "6": { run: check6, fingerprint: "sha256:f5340c074248425e8b8625346b7aa3d6ba9a18df44264a082c3e3d574c74c04f" },
  };
  /* explorer:checks:end */

  function pass(why) { return { fire: false, message: null, why: why }; }
  function stop(message, why) { return { fire: true, message: message, why: why }; }

  // 1. Skip if it's an audio file and an LRC file already exists.
  function check1(c) {
    const ext = splitext(c.file.name)[1];
    // is_audio_file_extension: casefold() in AUDIO_EXTENSIONS
    const audio = AUDIO_EXT.indexOf(ext.toLowerCase()) >= 0;
    const why = ["Extension " + (ext || "(none)") + " is " + (audio ? "" : "not ") + "an audio extension.",
                 "LRC_FOR_AUDIO_FILES is " + onOff(c.s.lrcForAudioFiles) + "."];
    if (audio && c.s.lrcForAudioFiles) {
      why.push("A .lrc file next to it: " + yesNo(c.file.lrc) + ".");
      if (c.file.lrc) return stop("Skipping " + c.base + ": LRC file already exists.", why);
    }
    return pass(why);
  }

  // 2. Audio language is unknown: two independent skip conditions for this case.
  function check2(c) {
    if (truthy(c.target)) return pass(["The language is known (" + label(c.target) + "), so this check does not apply."]);
    const why = ["The language is unknown."];
    why.push("SKIP_UNKNOWN_LANGUAGE is " + onOff(c.s.skipUnknownLanguage) + ".");
    if (c.s.skipUnknownLanguage) {
      return stop("Skipping " + c.base + ": Audio language unknown and SKIP_UNKNOWN_LANGUAGE is enabled.", why);
    }
    const subs = subtitleLanguages(c.s, c.file).length;
    why.push("SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST is " + onOff(c.s.skipIfNoLangButSubs) + "; embedded subtitle streams counted: " + subs +
      (c.s.ignoreForced ? " (forced streams are ignored)" : "") + ".");
    if (c.s.skipIfNoLangButSubs && subs > 0) {
      return stop("Skipping " + c.base + ": Audio language unknown but internal subtitles already exist.", why);
    }
    return pass(why);
  }

  // 3. Audio track checks: audio_langs is fetched when the caller did not pass it. Never skips.
  function check3(c) {
    return pass(["Audio track languages: " + names(c.audioLangs) + "."]);
  }

  // 3a. Skip if audio language is not in the preferred list.
  function check3a(c) {
    if (!c.s.limitToPreferred) return pass(["LIMIT_TO_PREFERRED_AUDIO_LANGUAGE is off."]);
    const why = ["Audio languages: " + names(c.audioLangs) + ". Preferred: " + names(c.s.preferred) + "."];
    if (!c.audioLangs.some(function (l) { return inList(l, c.s.preferred); })) {
      const list = c.s.preferred.map(function (l) {
        if (toName(l) === null) throw new TypeError("sequence item: expected str instance, NoneType found");
        return toName(l);
      });
      return stop("Skipping " + c.base + ": No preferred audio tracks found (looking for " + list.join(", ") + ")", why);
    }
    return pass(why);
  }

  // 3b. Skip if audio language is in the explicit skip list.
  function check3b(c) {
    const why = ["Audio languages: " + names(c.audioLangs) + ". SKIP_IF_AUDIO_LANGUAGES: " + names(c.s.skipAudio) + "."];
    if (c.audioLangs.some(function (l) { return inList(l, c.s.skipAudio); })) {
      return stop("Skipping " + c.base + ": Contains a skipped audio language.", why);
    }
    return pass(why);
  }

  // 4. Skip if a subtitle already exists in the target language (_target_subtitle_exists).
  function check4(c) {
    if (!c.s.skipIfTargetExists) return pass(["SKIP_IF_TARGET_SUBTITLES_EXIST is off."]);
    const r = targetSubtitleExists(c.s, c.file, c.target);
    return r.hit ? stop(r.message, r.why) : pass(r.why);
  }

  // 5a. Skip if an internal subtitle exists in the specifically configured language.
  function check5a(c) {
    const l = c.s.skipInternalLang;
    if (!truthy(l)) return pass(["SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE is not set."]);
    const found = hasInternalSubtitleInLanguage(c.s, c.file, l);
    const why = ["Looking for an embedded subtitle in " + label(l) + ": " + (found ? "found" : "none") + "."];
    if (found) return stop("Skipping " + c.base + ": Internal subtitles in " + toName(l) + " already exist.", why);
    return pass(why);
  }

  // 5b. Skip if any embedded subtitle language is in the skip list.
  function check5b(c) {
    const list = c.s.skipSubLangs;
    if (!list.length) return pass(["SKIP_SUBTITLE_LANGUAGES is not set."]);
    const langs = subtitleLanguages(c.s, c.file);
    const why = ["Embedded subtitle languages: " + names(langs) + ". SKIP_SUBTITLE_LANGUAGES: " + names(list) + "."];
    if (langs.some(function (l) { return inList(l, list); })) {
      return stop("Skipping " + c.base + ": Contains a skipped subtitle language.", why);
    }
    return pass(why);
  }

  // 6. Skip if an external subtitle exists matching the custom subtitle_language_name.
  function check6(c) {
    const s = c.s;
    if (!(s.skipIfExternal && namedOutputIsValid(s))) {
      return pass(["Needs SKIP_IF_EXTERNAL_SUBTITLES_EXIST on (" + onOff(s.skipIfExternal) + ") and SUBTITLE_LANGUAGE_NAME set to a valid language."]);
    }
    const externalLang = fromString(s.subtitleLanguageName);
    const m = externalSubtitleMatch(s, c.file, externalLang, true, s.onlySubgen);
    const why = ["Looking for a sidecar in " + label(externalLang) + ": " + (m || "none") + "."];
    if (m) return stop("Skipping " + c.base + ": External subtitles in " + toName(externalLang) + " already exist.", why);
    return pass(why);
  }

  const CHECK_ORDER = ["1", "2", "3", "3a", "3b", "4", "5a", "5b", "6"];

  // should_skip_file: run the checks in order until one fires.
  function shouldSkipFile(s, file, targetLanguage, audioLangs) {
    const base = file.name;
    const target = s.translate ? fromString("eng") : targetLanguage;   // translate always targets English
    const ctx = { s: s, file: file, target: target, audioLangs: audioLangs, base: base };
    const steps = [];
    let fired = null;
    for (const id of CHECK_ORDER) {
      if (fired) { steps.push({ id: id, status: "not-reached", message: null, why: [] }); continue; }
      const r = CHECKS[id].run(ctx);
      if (r.fire) { fired = { id: id, message: r.message }; steps.push({ id: id, status: "decided", message: r.message, why: r.why }); }
      else steps.push({ id: id, status: "passed", message: null, why: r.why });
    }
    return { skipped: !!fired, checkId: fired ? fired.id : null, message: fired ? fired.message : null, steps: steps };
  }

  // ---- admission gates: gen_subtitles_queue ----------------------------------------
  // A gate returns { stop, message, why } and may set ctx values for later gates.

  /* explorer:gates:begin */
  const GATES = {
    "task_queue.is_active": { run: gateIsActive, fingerprint: "sha256:2bf6d91a5566af8399f29ac4563e468ad0e290c9762a0eca854b75d41cbdfb65" },
    "has_audio": { run: gateHasAudio, fingerprint: "sha256:8f983fcc6c8f2143670d377fa9966a20143c09725e02e8af23270ca81c5e950a" },
    "choose_transcribe_language": { run: gateChooseLanguage, fingerprint: "sha256:6a15657b03e93c965abe0c7b094c60acdca1e9549bc0e33da91d5c510616a1eb" },
    "should_skip_file": { run: gateShouldSkip, fingerprint: "sha256:49efde4bff6da1f1803526f1f16c4bd116d6fd457aa408d84eed6beaea473ac8" },
    "detect_language": { run: gateDetectLanguage, fingerprint: "sha256:3ea911a5ad902f89e6fc75d943e97a8a478c216779e5b2c6b939d8704a5e4b26" },
  };
  /* explorer:gates:end */

  const GATE_ORDER = ["task_queue.is_active", "has_audio", "choose_transcribe_language", "should_skip_file", "detect_language"];

  // task_queue.is_active: a path that is queued or running is ignored.
  function gateIsActive(g) {
    if (g.input.alreadyQueued) {
      return { stop: true, level: "debug", message: "Ignored: " + g.file.name + " is already queued or processing.", why: ["The path is already queued or being processed."] };
    }
    return { stop: false, why: ["The path is not queued or running."] };
  }

  // has_audio: path is a file, video/audio extension, and a stream with an audio codec.
  function gateHasAudio(g) {
    const ext = splitext(g.file.name)[1].toLowerCase();
    if (VIDEO_EXT.indexOf(ext) < 0 && AUDIO_EXT.indexOf(ext) < 0) {
      return { stop: true, level: "none", message: null, why: ["Extension " + (ext || "(none)") + " is not in the video or audio extension lists, so the path is not treated as media."] };
    }
    // an audio stream counts when its codec_name is set and not 'none'
    const ok = g.file.audio.some(function (t) { return t.codec !== undefined && t.codec !== null && t.codec !== "none"; });
    if (!ok) return { stop: true, level: "debug", message: g.file.name + " doesn't have any audio to transcribe!", why: ["No audio stream with a usable codec was found."] };
    return { stop: false, why: ["A known media extension and an audio stream with a usable codec."] };
  }

  // choose_transcribe_language: forced language, then FORCE_DETECTED_LANGUAGE_TO, then the preferred audio language,
  // then the default audio track. LanguageCode.NONE when nothing matches.
  function chooseTranscribeLanguage(s, forced, tracks) {
    if (truthy(forced)) return { language: forced, why: "forced by the request" };
    if (truthy(s.forceDetectedTo)) return { language: s.forceDetectedTo, why: "FORCE_DETECTED_LANGUAGE_TO" };
    // find_language_audio_track: the first preferred language that a track has; a match on NONE is falsy
    for (const language of s.preferred) {
      if (tracks.some(function (t) { return eq(t.language, language); })) {
        if (truthy(language)) return { language: language, why: "the first PREFERRED_AUDIO_LANGUAGES entry that has a track" };
        break;
      }
    }
    // find_default_audio_track_language
    const def = tracks.find(function (t) { return t.default === true; });
    if (def && truthy(def.language)) return { language: def.language, why: "the default audio track" };
    return { language: NONE, why: "no forced language, no preferred track and no default track with a language tag" };
  }

  function gateChooseLanguage(g) {
    const r = chooseTranscribeLanguage(g.s, fromString(g.input.forceLanguage || ""), audioTracks(g.file));
    g.language = r.language;
    return { stop: false, why: ["Language: " + label(r.language) + " (" + r.why + ")."] };
  }

  function gateShouldSkip(g) {
    const r = shouldSkipFile(g.s, g.file, g.language, audioLanguages(g.file));
    g.skip = r;
    return { stop: r.skipped, message: r.message, why: [r.skipped ? "Check " + r.checkId + " fired." : "No skip check fired."] };
  }

  // the detect-language fork: no language known and detection enabled
  function gateDetectLanguage(g) {
    const detect = !truthy(g.language) && g.s.detectLanguage;
    return { stop: false, detect: detect, why: [detect ? "The language is unknown and SHOULD_WHISPER_DETECT_AUDIO_LANGUAGE is on: a detection job is queued first."
      : "A transcription job is queued."] };
  }

  // ---- _planned_subtitle_exists: the worker's recheck when it takes the job off the queue ----------
  /* explorer:recheck:begin */
  const RECHECK = { run: recheck, fingerprint: "sha256:b0c00d6464a2de2c8c86c288c2a3e4a4a78d6ee1ae2d7a924698b4879f34a046" };
  /* explorer:recheck:end */

  // Only checks 1 and 4, only while SKIP_IF_TARGET_SUBTITLES_EXIST is on. `file` is the folder as it is now.
  function recheck(s, file, language) {
    if (!s.skipIfTargetExists) return { skips: false, message: null, why: ["SKIP_IF_TARGET_SUBTITLES_EXIST is off, so nothing is rechecked."] };
    const ext = splitext(file.name)[1];
    if (AUDIO_EXT.indexOf(ext.toLowerCase()) >= 0 && s.lrcForAudioFiles && file.lrc) {
      return { skips: true, message: null, why: ["An .lrc file now exists next to this audio file."] };
    }
    const r = targetSubtitleExists(s, file, s.translate ? fromString("eng") : language);
    return { skips: r.hit, message: r.message, why: r.why };
  }

  // gen_subtitles_queue, up to the point where the task is queued, then the recheck.
  // input = { settings (env-style values), file, forceLanguage, alreadyQueued, later: {sidecars, lrc} }
  function evaluate(input) {
    const s = parseSettings(input.settings);
    const g = { s: s, file: input.file, input: input, language: NONE, skip: null };
    const steps = [];
    let stoppedBy = null, stopMessage = null;
    for (const id of GATE_ORDER) {
      if (stoppedBy) { steps.push({ kind: "gate", id: id, status: "not-reached", message: null, why: [] }); continue; }
      const r = GATES[id].run(g);
      if (r.stop) {
        stoppedBy = id; stopMessage = r.message || null;
        steps.push({ kind: "gate", id: id, status: "decided", message: r.message || null, why: r.why || [], level: r.level || "info" });
      } else {
        steps.push({ kind: "gate", id: id, status: "passed", message: null, why: r.why || [], detect: r.detect });
      }
    }
    const detect = !stoppedBy && steps[steps.length - 1].detect === true;
    const outcome = stoppedBy ? (stoppedBy === "should_skip_file" ? "skipped" : "rejected") : (detect ? "queued-detect" : "queued");
    let rc = null;
    if (outcome === "queued") {
      const later = input.later || { sidecars: [], lrc: false };
      const now = { name: input.file.name, audio: input.file.audio, subs: input.file.subs,
        sidecars: input.file.sidecars.concat(later.sidecars || []), lrc: !!(input.file.lrc || later.lrc) };
      rc = recheck(s, now, g.language);
    }
    return {
      steps: steps,
      skipSteps: g.skip ? g.skip.steps : null,
      rejectedBy: stoppedBy && stoppedBy !== "should_skip_file" ? stoppedBy : null,
      skipped: stoppedBy === "should_skip_file",
      checkId: g.skip ? g.skip.checkId : null,
      message: stopMessage,
      language: truthy(g.language) ? g.language.iso1 : null,
      languageName: truthy(g.language) ? g.language.en : null,
      outcome: outcome,
      recheck: rc,
      expectedOutput: nameSubtitle(s, input.file, s.translate ? fromString("eng") : g.language),
    };
  }

  // fingerprints the file was written against, for the build and the page: {"check:4": "sha256:...", "gate:has_audio": ..., "recheck": ...}
  function fingerprints() {
    const out = {};
    Object.keys(CHECKS).forEach(function (id) { out["check:" + id] = CHECKS[id].fingerprint; });
    Object.keys(GATES).forEach(function (id) { out["gate:" + id] = GATES[id].fingerprint; });
    out["recheck"] = RECHECK.fingerprint;
    return out;
  }

  root.Checks = {
    init: init, evaluate: evaluate, fromString: fromString, fromIso6392: fromIso6392, nameSubtitle: function (settings, file, language) {
      return nameSubtitle(parseSettings(settings), file, language);
    },
    fingerprints: fingerprints, CHECK_ORDER: CHECK_ORDER, GATE_ORDER: GATE_ORDER,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = root.Checks;
})(typeof window !== "undefined" ? window : globalThis);
