// Dienstbericht form: remember the Verfasser on this device, keep the
// "Person aus anderer Abteilung" picker from loading an Abteilung twice,
// offer further Ausbildungsmodule as the report's duration allows, and keep
// an unsent form on the device so it survives a new login (same user only).
(function () {
  "use strict";
  var KEY = "feueron-mobil.verfasser";

  function storage() {
    try { return window.localStorage; } catch (e) { return null; }
  }

  function setupVerfasser() {
    var field = document.getElementById("verfasser");
    var store = storage();
    if (!field || !store) return;
    var saved = store.getItem(KEY);
    var form0 = field.form;
    if (form0 && form0.getAttribute("data-draft") === "restored") saved = null;  // the draft wins
    if (saved) field.value = saved.slice(0, field.maxLength > 0 ? field.maxLength : 50);
    var form = field.form;
    if (form) {
      form.addEventListener("submit", function () {
        var value = field.value.trim();
        if (value) store.setItem(KEY, value); else store.removeItem(KEY);
      });
    }
  }

  // After another Abteilung's people were loaded: disable it in the picker.
  function markLoaded() {
    var picker = document.getElementById("weitere-wahl");
    if (!picker) return;
    var loaded = Array.prototype.map.call(
      document.querySelectorAll("input[name='weitere_abteilung']"), function (i) { return i.value; });
    Array.prototype.forEach.call(picker.options, function (o) {
      if (o.value && loaded.indexOf(o.value) !== -1) o.disabled = true;
    });
    picker.value = "";
  }

  // Ausbildungsmodule: one per full 45 minutes of the report (the server checks it too).
  function minutesOfReport() {
    var begin = document.querySelector("input[name='beginn']");
    var end = document.querySelector("input[name='ende']");
    var parse = function (el) {
      var m = el && /^(\d{1,2}):(\d{2})/.exec(el.value);
      return m ? Number(m[1]) * 60 + Number(m[2]) : null;
    };
    var a = parse(begin), b = parse(end);
    if (a === null || b === null) return null;
    return b > a ? b - a : b + 1440 - a;  // after midnight: the end is on the next day
  }

  function hhmm(minutes) {
    var h = Math.floor(minutes / 60), m = minutes % 60;
    return h + ":" + (m < 10 ? "0" : "") + m;
  }

  // The report's duration next to the times; a typo like 19:00–18:00 would be 23 hours.
  function updateDuration() {
    var out = document.getElementById("dauer");
    if (!out) return;
    var minutes = minutesOfReport();
    var begin = document.querySelector("input[name='beginn']");
    var end = document.querySelector("input[name='ende']");
    if (minutes === null) { out.textContent = ""; return; }
    var text = "Dauer: " + hhmm(minutes) + " Std.";
    if (end.value <= begin.value) text += " (Ende am nächsten Tag)";
    if (minutes > 12 * 60) text += " Länger als 12 Stunden: bitte Beginn und Ende prüfen.";
    out.textContent = text;
  }

  function moduleRows() {
    var list = document.getElementById("module-liste");
    return list ? Array.prototype.slice.call(list.querySelectorAll("li.module")) : [];
  }

  function updateModules() {
    var list = document.getElementById("module-liste");
    var button = document.getElementById("modul-dazu");
    var note = document.getElementById("modul-grenze");
    if (!list || !button) return;
    var rows = moduleRows();
    var per = Number(list.getAttribute("data-minutes")) || 45;
    var minutes = minutesOfReport();
    var allowed = minutes === null ? 1 : Math.max(1, Math.min(rows.length, Math.floor(minutes / per)));
    var shown = rows.filter(function (r) { return !r.hidden; }).length;
    button.disabled = shown >= allowed;
    if (!note) return;
    if (minutes === null) {
      note.textContent = "Mit Beginn und Ende zeigt sich, wie viele Module möglich sind.";
    } else {
      var text = "Bei " + hhmm(minutes) + " Std. " +
        (allowed === 1 ? "ist 1 Modul" : "sind bis zu " + allowed + " Module") + " möglich.";
      if (shown > allowed) text += " Bitte überzählige Module auf „– keins –“ setzen.";
      note.textContent = text;
    }
  }

  function addModule() {
    var next = moduleRows().filter(function (r) { return r.hidden; })[0];
    if (!next) return;
    next.hidden = false;
    var select = next.querySelector("select");
    if (select) select.focus();
    updateModules();
  }

  // --- Errors: mark the fields for screen readers, and go to the first one -------------
  // Each message is <small class="field-error" id="err-NAME"> below its field NAME.
  function markErrors(focus) {
    var form = draftForm();
    if (!form) return;
    var first = null;
    Array.prototype.forEach.call(form.querySelectorAll(".field-error[id^='err-']"), function (msg) {
      var field = form.elements.namedItem(msg.id.slice(4));
      if (field && field.length !== undefined && !field.tagName) field = field[0];  // radio/checkbox list
      if (!field || !field.setAttribute) return;
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-describedby", msg.id);
      if (!first && field.offsetParent !== null) first = field;
    });
    if (focus && first) first.focus();
  }

  // The progress page announces a step only when it changed, not on every poll.
  function announceProgress() {
    var out = document.getElementById("fortschritt-ansage");
    var now = document.querySelector("#fortschritt .status");
    if (out && now && out.textContent !== now.textContent) out.textContent = now.textContent;
  }

  // --- People: filter by name (ticked people always stay visible) and count the ticked ones --
  function fold(text) {
    return text.toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue")
      .replace(/ß/g, "ss").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }

  function filterPeople() {
    var field = document.getElementById("personen-filter");
    if (!field) return;
    var words = fold(field.value).split(/\s+/).filter(Boolean);
    Array.prototype.forEach.call(document.querySelectorAll("#personen li.person"), function (row) {
      var box = row.querySelector("input[name='person']");
      var label = row.querySelector(".check span");
      var name = fold(label ? label.textContent : "");
      var match = words.every(function (w) { return name.indexOf(w) !== -1; });
      row.hidden = !(match || (box && box.checked));
      // several Feuerwehren: a loaded group with a match opens
      var group = row.closest("details.fire-group");
      if (group && words.length && match) group.open = true;
    });
  }

  function countPeople() {
    var out = document.getElementById("personen-gewaehlt");
    if (!out) return;
    var n = document.querySelectorAll("#personen input[name='person']:checked").length;
    out.textContent = n + " ausgewählt";
  }

  function setupPeople() {
    var tools = document.querySelector(".people-tools");
    if (tools) tools.hidden = false;
    filterPeople();
    countPeople();
  }

  // --- Einweisungsfahrt: the vehicle is one of those ticked in the report ----------
  // The server lists the vehicles it knew; vehicles of a Feuerwehr loaded later only show up
  // here. Only vehicles marked data-einweisung (no private cars, trailers or buildings) are offered.
  function tickedVehicles() {
    var out = [];
    Array.prototype.forEach.call(
      document.querySelectorAll("input[name='fahrzeug'][data-einweisung]:checked"), function (box) {
        var label = box.closest("label");
        var text = label ? label.textContent.replace(/\s+/g, " ").trim() : box.value;
        if (!out.some(function (v) { return v.value === box.value; })) out.push({ value: box.value, text: text });
      });
    return out;
  }

  function syncEinweisung() {
    var vehicles = tickedVehicles();
    Array.prototype.forEach.call(document.querySelectorAll("select[data-einweisung-fahrzeug]"), function (sel) {
      var current = sel.value;
      while (sel.options.length > 1) sel.remove(1);
      vehicles.forEach(function (v) {
        var option = new Option(v.text, v.value);
        option.selected = v.value === current;
        sel.add(option);
      });
    });
  }

  // --- Draft: the unsent form, kept on this device for one account ---------------
  // Stored per owner (an anonymous marker of the account the page was made for). After
  // a new login the fresh form asks the server to fill it in again (/dienstbericht/entwurf).
  var DRAFT = "feueron-mobil.entwurf.";
  var DRAFT_MS = 12 * 3600 * 1000;
  var NOT_KEPT = { csrf_token: true, report_token: true };
  // A second draft: put aside while the form of a report that was not saved is on the screen.
  var ASIDE = ".danach";
  var saveTimer = null;

  function draftForm() { return document.getElementById("bericht"); }

  function draftKey(form) {
    var owner = form && form.getAttribute("data-draft-owner");
    return owner && /^[0-9a-f]{32}$/.test(owner) ? DRAFT + owner : null;
  }

  function readDraft(store, key) {
    try {
      var d = JSON.parse(store.getItem(key) || "null");
      return d && typeof d.saved === "number" && Array.isArray(d.entries) ? d : null;
    } catch (e) { return null; }
  }

  function draftKeys(store) {
    var keys = [];
    for (var i = 0; i < store.length; i++) {
      var k = store.key(i);
      if (k && k.indexOf(DRAFT) === 0) keys.push(k);
    }
    return keys;
  }

  // The outcome page of a report that was not saved shows its form again (data-draft-of: the
  // token it was sent with). The draft kept here may be another report's, promised to stay:
  // it is put aside, and comes back once this report is sent or discarded.
  function putAside(store, key, of) {
    var d = readDraft(store, key);
    if (!d || !d.entries.length || d.token === of || d.of === of) return;
    try { store.setItem(key + ASIDE, JSON.stringify(d)); } catch (e) { /* storage full */ }
  }

  function bringBack(store) {
    draftKeys(store).forEach(function (k) {
      var key = k.slice(0, -ASIDE.length);
      if (k.slice(-ASIDE.length) !== ASIDE || store.getItem(key) !== null) return;
      try {
        store.setItem(key, store.getItem(k));
        store.removeItem(k);
      } catch (e) { /* storage full: it stays where it is */ }
    });
  }

  // sending: the form is on its way to feueron. Its draft is marked (pending) before the
  // request leaves, so a lost answer cannot make it look unsent. A page that comes back with
  // the form (not saved, needs correcting) saves the draft again without the mark; when the
  // outcome is unclear, the server keeps it in the form instead (entwurf_gesendet).
  // A marker cookie tells the server that this device keeps a draft: /dienstbericht/neu then
  // shows a small loading page and this script sends the draft, instead of building the form
  // twice. Only "1": the draft itself never leaves the device this way.
  function markDrafts(store) {
    var secure = window.location.protocol === "https:" ? "; secure" : "";
    var age = draftKeys(store).length ? DRAFT_MS / 1000 : 0;
    document.cookie = "fm_entwurf=1; path=/dienstbericht; max-age=" + age + "; samesite=strict" + secure;
  }

  function saveDraft(sending) {
    var form = draftForm(), store = storage(), key = draftKey(form);
    if (!form || !store || !key) return;
    var entries = [];
    new FormData(form).forEach(function (value, name) {
      if (!NOT_KEPT[name] && typeof value === "string") entries.push([name, value]);
    });
    // the form's one-time token: once feueron has this report, its draft goes (and only it)
    var token = form.elements.namedItem("report_token");
    try {
      store.setItem(key, JSON.stringify({ saved: Date.now(), entries: entries,
                                          token: token ? token.value : "", pending: sending === true,
                                          of: form.getAttribute("data-draft-of") || "" }));
    } catch (e) { /* storage full or blocked: the form still works */ }
    markDrafts(store);
  }

  // While the form is being sent its draft is marked; saving it again would take the mark off.
  function sending(form) { return form.getAttribute("aria-busy") === "true"; }

  function saveSoon(e) {
    var form = draftForm();
    if (!form || sending(form) || (e && e.target && e.target.form !== form)) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(function () { if (!sending(form)) saveDraft(false); }, 400);
  }

  // The loading page cannot restore anything (storage blocked, no account): the empty form,
  // and the marker goes so the next visit does not come here again.
  function openEmptyForm() {
    var secure = window.location.protocol === "https:" ? "; secure" : "";
    document.cookie = "fm_entwurf=; path=/dienstbericht; max-age=0; samesite=strict" + secure;
    window.location.replace("/dienstbericht/neu?ohne_entwurf=1");
  }

  function setupDraft() {
    var store = storage();
    if (!store) {
      if (document.querySelector("form[data-draft-loading]")) openEmptyForm();
      return;
    }
    draftKeys(store).forEach(function (k) {  // old drafts of any account go
      var d = readDraft(store, k);
      if (!d || !(Date.now() - d.saved < DRAFT_MS)) store.removeItem(k);
    });
    if (document.querySelector("[data-draft-clear]")) {  // logged out on purpose
      draftKeys(store).forEach(function (k) { store.removeItem(k); });
      markDrafts(store);
      return;
    }
    var sent = document.querySelector("[data-draft-sent]");
    if (sent) {  // this report is with feueron now: its draft must not come back as unsent
      var sentToken = sent.getAttribute("data-draft-sent");
      draftKeys(store).forEach(function (k) {
        var d = readDraft(store, k);
        if (d && sentToken && d.token === sentToken) store.removeItem(k);
      });
    }
    var pending = document.querySelector("[data-draft-pending]");
    if (pending) {  // being entered: kept, marked, until the outcome is known
      var pendingToken = pending.getAttribute("data-draft-pending");
      draftKeys(store).forEach(function (k) {
        var d = readDraft(store, k);
        if (d && pendingToken && d.token === pendingToken && !d.pending) {
          d.pending = true;
          try { store.setItem(k, JSON.stringify(d)); } catch (e) { /* storage full */ }
        }
      });
    }
    bringBack(store);
    markDrafts(store);
    var form = draftForm(), key = draftKey(form);
    var loading = !!form && form.hasAttribute("data-draft-loading");
    if (loading && (!key || !(readDraft(store, key) || { entries: [] }).entries.length)) {
      // the marker was for another account's draft (or an old one): the empty form
      openEmptyForm();
      return;
    }
    if (!form || !key) return;
    form.addEventListener("submit", function (e) {  // kept until the report is in feueron
      if (e.defaultPrevented) return;  // a second tap (busy.js): nothing is sent
      clearTimeout(saveTimer);
      saveDraft(true);
    });
    if (form.hasAttribute("data-draft-of")) putAside(store, key, form.getAttribute("data-draft-of"));
    if (form.getAttribute("data-draft") !== "fresh") saveDraft(false);  // shown with values: keep them
    var draft = form.getAttribute("data-draft") === "fresh" ? readDraft(store, key) : null;
    if (!draft || !draft.entries.length) return;
    // Fill the form in again: the server renders it with the draft's values.
    var post = document.createElement("form");
    post.method = "post";
    post.action = "/dienstbericht/entwurf";
    post.hidden = true;
    var add = function (name, value) {
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      post.appendChild(input);
    };
    add("csrf_token", form.elements.namedItem("csrf_token").value);
    var marked = false;  // sent, outcome unknown: check feueron first
    draft.entries.forEach(function (e) {
      if (Array.isArray(e) && typeof e[0] === "string" && typeof e[1] === "string" && !NOT_KEPT[e[0]]) {
        if (e[0] === "entwurf_gesendet") { if (marked) return; marked = true; }
        add(e[0], e[1]);
      }
    });
    if (draft.pending && !marked) add("entwurf_gesendet", "1");
    document.body.appendChild(post);
    post.submit();
  }

  function discardDraft() {
    var store = storage(), key = draftKey(draftForm());
    if (store && key) store.removeItem(key);
    if (store) markDrafts(store);
    window.location.href = "/dienstbericht/neu";
  }

  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "modul-dazu") addModule();
    if (e.target && e.target.id === "entwurf-verwerfen") discardDraft();
  });
  document.addEventListener("change", function (e) {
    var name = e.target && e.target.name;
    if (name === "beginn" || name === "ende") { updateModules(); updateDuration(); }
  });
  document.addEventListener("input", function (e) {
    if (e.target && e.target.id === "personen-filter") filterPeople();
  });
  // Enter in a field (or "send" on a phone's keyboard) must not send a half-filled report:
  // only its button does.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target && e.target.tagName === "INPUT" && e.target.closest("#bericht")) e.preventDefault();
  });
  document.addEventListener("change", function (e) {
    if (e.target && e.target.name === "person") countPeople();
    var name = (e.target && e.target.name) || "";
    if (name === "fahrzeug") syncEinweisung();
  });
  document.addEventListener("DOMContentLoaded", setupPeople);
  document.addEventListener("DOMContentLoaded", function () { markErrors(true); });
  document.addEventListener("htmx:afterSettle", function () { markErrors(false); announceProgress(); });
  document.addEventListener("htmx:afterSettle", setupPeople);
  document.addEventListener("DOMContentLoaded", syncEinweisung);
  document.addEventListener("htmx:afterSettle", syncEinweisung);
  document.addEventListener("input", saveSoon);
  document.addEventListener("change", saveSoon);
  document.addEventListener("htmx:afterSettle", function () { if (draftForm()) saveSoon(); });
  document.addEventListener("DOMContentLoaded", setupDraft);
  document.addEventListener("DOMContentLoaded", setupVerfasser);
  document.addEventListener("DOMContentLoaded", updateModules);
  document.addEventListener("DOMContentLoaded", updateDuration);
  document.addEventListener("htmx:afterSettle", markLoaded);
  document.addEventListener("htmx:afterSettle", updateModules);
})();
