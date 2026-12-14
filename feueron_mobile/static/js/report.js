// Dienstbericht form: remember the Verfasser on this device, keep the
// "Person aus anderer Abteilung" picker from loading an Abteilung twice, and
// offer further Ausbildungsmodule as the report's duration allows.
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
      var h = Math.floor(minutes / 60), m = minutes % 60;
      var text = "Bei " + h + ":" + (m < 10 ? "0" : "") + m + " Std. " +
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

  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "modul-dazu") addModule();
  });
  document.addEventListener("change", function (e) {
    var name = e.target && e.target.name;
    if (name === "beginn" || name === "ende") updateModules();
  });
  document.addEventListener("DOMContentLoaded", setupVerfasser);
  document.addEventListener("DOMContentLoaded", updateModules);
  document.addEventListener("htmx:afterSettle", markLoaded);
  document.addEventListener("htmx:afterSettle", updateModules);
})();
