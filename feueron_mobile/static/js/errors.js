// When a part of the page can't be loaded (no connection, an error page of the proxy, feueron
// refusing): say so and offer another try. htmx alone shows nothing, and the old content would
// stay under the new choice. The report form is never touched: there only the dropdown that
// failed goes back to its last value.
(function () {
  "use strict";
  var OFFLINE = "Keine Verbindung.";
  var FAILED = "Das konnte nicht geladen werden.";
  var leaving = false, leavingTimer = null;
  var good = new WeakMap();  // a report form's dropdown -> the value its content belongs to

  // Requests cut off because the page is being left are no errors. A mailto: or tel: link
  // announces leaving too, and the page stays: so only for a moment.
  window.addEventListener("beforeunload", function () {
    leaving = true;
    clearTimeout(leavingTimer);
    leavingTimer = setTimeout(function () { leaving = false; }, 3000);
  });
  window.addEventListener("pageshow", function () { leaving = false; remember(); });

  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  function remember() {
    each(document.querySelectorAll("#bericht select[hx-get]"), function (sel) {
      if (!sel.disabled) good.set(sel, sel.value);  // disabled: its request is still running
    });
  }

  function message(xhr) {
    if (!xhr || !xhr.status) return OFFLINE;
    var type = xhr.getResponseHeader("Content-Type") || "";
    var text = (xhr.responseText || "").trim();
    // the app's own answers are one plain sentence; a proxy's error page is HTML
    return type.indexOf("text/plain") === 0 && text && text.length <= 300 ? text : FAILED;
  }

  function box(text, retry) {
    var p = document.createElement("p");
    p.className = "alert alert-error request-error";
    p.setAttribute("role", "alert");
    p.appendChild(document.createTextNode(text + " "));
    if (retry) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "btn-secondary";
      button.textContent = "Erneut versuchen";
      button.addEventListener("click", retry);
      p.appendChild(button);
    }
    return p;
  }

  function clear(target) {
    each(target.querySelectorAll(":scope > .request-error"), function (p) { p.remove(); });
    each(target.querySelectorAll(":scope > [data-request-hidden]"), function (el) {
      el.hidden = false;
      el.removeAttribute("data-request-hidden");
    });
  }

  function clearSelect(sel) {
    var place = sel.closest("label") || sel;
    var next = place.nextElementSibling;
    if (next && next.classList.contains("request-error")) next.remove();
  }

  function isFormSelect(elt) { return elt.tagName === "SELECT" && !!elt.closest("#bericht"); }

  function show(e) {
    var d = e.detail, elt = d.elt, target = d.target;
    if (leaving || !elt || !target || !document.contains(elt)) return;
    var text = message(d.xhr);
    if (isFormSelect(elt)) {
      var wanted = elt.value;
      elt.value = good.has(elt) ? good.get(elt) : "";
      clearSelect(elt);
      (elt.closest("label") || elt).insertAdjacentElement("afterend", box(text, function () {
        elt.value = wanted;
        elt.dispatchEvent(new Event("change", { bubbles: true }));
      }));
      elt.dispatchEvent(new Event("input", { bubbles: true }));  // the draft keeps the old value again
      return;
    }
    var again = (elt.getAttribute("hx-trigger") || "").indexOf("every") === 0;
    if (again) {  // asks again by itself; the next answer replaces the note
      if (!target.querySelector(":scope > .request-error")) {
        target.appendChild(box(OFFLINE + " Es wird weiter versucht.", null));
      }
      return;
    }
    clear(target);
    // hidden, not removed: the element that asks again may be in there
    each(target.children, function (el) {
      if (el.hidden) return;
      el.hidden = true;
      el.setAttribute("data-request-hidden", "");
    });
    var path = d.requestConfig.path;
    target.insertBefore(box(text, function () {
      var asked = window.htmx.ajax("GET", path, { source: elt, target: target });
      if (asked) asked.catch(function () { /* shown by the events below */ });
    }), target.firstChild);
  }

  document.addEventListener("htmx:responseError", show);
  document.addEventListener("htmx:sendError", show);
  document.addEventListener("htmx:timeout", show);
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt, target = e.detail.target;
    if (isFormSelect(elt)) clearSelect(elt);
    else if (target && (elt.getAttribute("hx-trigger") || "").indexOf("every") !== 0) clear(target);
  });
  // The new content is in the page: its Abteilung is the good one at once. htmx settles a moment
  // later, and by then another one may be chosen. (The other dropdown, #weitere-wahl, always
  // goes back to empty.)
  document.addEventListener("htmx:afterRequest", function (e) {
    var elt = e.detail.elt;
    if (e.detail.successful && isFormSelect(elt) && elt.name === "abteilung") good.set(elt, elt.value);
  });
  document.addEventListener("htmx:afterSettle", function () { setTimeout(remember, 0); });
  document.addEventListener("DOMContentLoaded", remember);
})();
