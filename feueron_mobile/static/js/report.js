// Dienstbericht form: remember the Verfasser on this device, and keep the
// "Person aus anderer Abteilung" picker from loading an Abteilung twice.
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

  document.addEventListener("DOMContentLoaded", setupVerfasser);
  document.addEventListener("htmx:afterSettle", markLoaded);
})();
