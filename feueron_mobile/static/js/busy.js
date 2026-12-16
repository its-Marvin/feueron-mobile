// Forms that talk to feueron take seconds. While one is sent: its button is disabled and says
// so, and a second tap does nothing (a second login would leave the first one's session behind).
(function () {
  "use strict";

  document.addEventListener("submit", function (e) {
    var form = e.target;
    var text = form && form.getAttribute && form.getAttribute("data-busy");
    if (!text) return;
    if (form.getAttribute("aria-busy") === "true") { e.preventDefault(); return; }
    if (e.defaultPrevented) return;
    form.setAttribute("aria-busy", "true");
    var button = form.querySelector("button[type='submit']");
    if (button) {
      button.setAttribute("data-label", button.textContent);
      button.textContent = text;
      button.disabled = true;
    }
  });

  // Back to a page kept in the browser's cache: its form can be sent again.
  window.addEventListener("pageshow", function () {
    Array.prototype.forEach.call(document.querySelectorAll("form[aria-busy='true']"), function (form) {
      form.removeAttribute("aria-busy");
      var button = form.querySelector("button[type='submit'][data-label]");
      if (button) {
        button.textContent = button.getAttribute("data-label");
        button.disabled = false;
      }
    });
  });
})();
