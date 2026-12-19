// The menu button of narrow screens (a <details>): closes on a tap outside it, on Esc and
// when the screen gets wide enough for the links in the bar. Works without this file too.
(function () {
  "use strict";

  function menus() { return document.querySelectorAll("details[data-menu][open]"); }
  function close(except) {
    Array.prototype.forEach.call(menus(), function (m) { if (m !== except) m.removeAttribute("open"); });
  }

  document.addEventListener("click", function (e) {
    close(e.target.closest ? e.target.closest("details[data-menu]") : null);
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    var open = menus();
    if (!open.length) return;
    close(null);
    var summary = open[0].querySelector("summary");
    if (summary) summary.focus();
  });
  window.addEventListener("pageshow", function () { close(null); });  // back from the cache
})();
