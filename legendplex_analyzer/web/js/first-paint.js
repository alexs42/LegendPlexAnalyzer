// The first paint, before the application loads: the look the operator chose, and, when the opening will run, the
// dark blue of the opening, so that no pale page flashes before it. Kept tiny and classic (not a module) so that it
// runs before the first paint.
(function () {
  var root = document.documentElement;
  var theme = "light";
  try { theme = localStorage.getItem("lpa-theme") === "dark" ? "dark" : "light"; } catch (e) { /* storage may be unavailable */ }
  try { var u = new URLSearchParams(location.search).get("look"); if (u === "night") theme = "dark"; if (u === "ink") theme = "light"; } catch (e) { /* old browser */ }
  root.setAttribute("data-theme", theme);
  root.setAttribute("data-look", theme === "dark" ? "night" : "ink");
  var opening = false;
  try {
    opening = !sessionStorage.getItem("lpa-opened") && !new URLSearchParams(location.search).has("session") &&
      !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  } catch (e) { opening = false; }
  if (opening) root.classList.add("opening-pending");
})();
