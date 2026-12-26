// The Tauglichkeiten table. Its head sticks to the page, so head and body each scroll sideways
// on their own: this keeps them in step. It also puts the dates shown on a tap or hover where
// they fit on the screen, since the body would cut them off at its edge.
(function () {
  "use strict";

  // The part moved by us last, and where to: its own scroll event must not move the other back.
  var follower = null, movedTo = 0;

  function sync(el) {
    if (el === follower && Math.abs(el.scrollLeft - movedTo) < 1) return;
    var other = el.tagName === "THEAD" ? el.parentNode.tBodies[0] : el.parentNode.tHead;
    if (!other || Math.abs(other.scrollLeft - el.scrollLeft) < 1) return;
    other.scrollLeft = el.scrollLeft;
    follower = other;
    movedTo = other.scrollLeft;
  }

  var GAP = 6, EDGE = 8;
  function placeTips() {
    var tips = document.querySelectorAll(".tg-table .tg:hover .tg-tip, .tg-table .tg:focus .tg-tip");
    if (!tips.length) return;
    var bar = document.querySelector(".topbar"), legend = document.querySelector(".tg-legend");
    var top = (bar ? bar.getBoundingClientRect().bottom : 0) + EDGE;
    var bottom = (legend ? Math.min(legend.getBoundingClientRect().top, window.innerHeight) : window.innerHeight) - EDGE;
    var width = document.documentElement.clientWidth;
    Array.prototype.forEach.call(tips, function (tip) {
      var icon = tip.parentNode.getBoundingClientRect();
      tip.style.position = "fixed";
      tip.style.right = "auto";
      var box = tip.getBoundingClientRect();
      var y = icon.bottom + GAP;
      if (y + box.height > bottom && icon.top - GAP - box.height >= top) y = icon.top - GAP - box.height;
      tip.style.top = y + "px";
      tip.style.left = Math.max(EDGE, Math.min(icon.right - box.width, width - EDGE - box.width)) + "px";
    });
  }

  // Moving on with the keyboard: the focus must not end up behind the head, the legend or the
  // column of names, or cut off at the edge. The browser only counts the page and the table.
  function showFocus() {
    var el = document.activeElement;
    var body = el && el.closest && el.closest(".tg-table > tbody");
    if (!body || !el.matches(":focus-visible")) return;
    var at = el.getBoundingClientRect(), frame = body.getBoundingClientRect();
    var legend = document.querySelector(".tg-legend");
    if (el.closest("td")) {
      var left = el.closest("tr").cells[0].getBoundingClientRect().right + EDGE;
      var right = Math.min(frame.right, document.documentElement.clientWidth) - EDGE;
      if (at.left < left) body.scrollLeft -= left - at.left;
      else if (at.right > right) body.scrollLeft += at.right - right;
    }
    var top = body.parentNode.tHead.offsetHeight + EDGE, bar = document.querySelector(".topbar");
    if (bar) top += bar.getBoundingClientRect().bottom;
    var bottom = window.innerHeight - EDGE;
    if (legend && getComputedStyle(legend).position === "sticky") bottom -= legend.offsetHeight;
    var by = at.top < top ? at.top - top : (at.bottom > bottom ? at.bottom - bottom : 0);
    if (by) window.scrollBy({ top: by, behavior: "instant" });
  }

  document.addEventListener("focusin", function () { requestAnimationFrame(showFocus); });
  document.addEventListener("scroll", function (e) {  // scroll events don't bubble: capture
    if (e.target.matches && e.target.matches(".tg-table > thead, .tg-table > tbody")) sync(e.target);
    placeTips();
  }, true);
  document.addEventListener("mouseover", placeTips);
  document.addEventListener("focusin", placeTips);
  window.addEventListener("resize", placeTips);
})();
