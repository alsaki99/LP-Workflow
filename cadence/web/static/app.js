/* LP-Workflow: progressive enhancement only. Every page works without this file.
   No dependencies, no network calls, nothing stored but the density choice. */
(function () {
  "use strict";

  var DENSITY_KEY = "cadence.density";
  var root = document.documentElement;
  root.classList.add("js");

  function readDensity() {
    try { return window.localStorage.getItem(DENSITY_KEY); } catch (e) { return null; }
  }
  function writeDensity(v) {
    try { window.localStorage.setItem(DENSITY_KEY, v); } catch (e) { /* private mode: ignore */ }
  }
  function applyDensity(v) {
    root.classList.toggle("compact-rows", v === "compact");
    var btn = document.getElementById("density");
    if (btn) {
      btn.setAttribute("aria-pressed", v === "compact" ? "true" : "false");
      var label = btn.querySelector("[data-label]");
      if (label) { label.textContent = v === "compact" ? "Comfortable rows" : "Compact rows"; }
    }
  }
  applyDensity(readDensity());

  // Keep the menu visible at desktop sizes and let the native disclosure handle narrow screens.
  var navigation = document.querySelector("details.nav-disclosure");
  if (navigation) {
    var narrow = window.matchMedia("(max-width: 900px)");
    function syncNavigation() { navigation.open = !narrow.matches; }
    syncNavigation();
    if (narrow.addEventListener) { narrow.addEventListener("change", syncNavigation); }
    else { narrow.addListener(syncNavigation); }
  }

  document.addEventListener("click", function (e) {
    var t = e.target.closest ? e.target.closest("button, a") : null;
    if (!t) { return; }
    if (t.id === "density") {
      var next = root.classList.contains("compact-rows") ? "comfortable" : "compact";
      writeDensity(next);
      applyDensity(next);
    }
    if (t.hasAttribute("data-copy")) {
      var text = t.getAttribute("data-copy");
      var done = function () {
        var label = t.querySelector("[data-label]");
        if (label) {
          var old = label.textContent;
          label.textContent = "Copied";
          window.setTimeout(function () { label.textContent = old; }, 1600);
        }
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      }
    }
    if (t.hasAttribute("data-open-dialog")) {
      var d = document.getElementById(t.getAttribute("data-open-dialog"));
      if (d && d.showModal) { d.showModal(); }
    }
    if (t.hasAttribute("data-close-dialog")) {
      var dd = t.closest("dialog");
      if (dd) { dd.close(); }
    }
  });

  var listOptions = document.querySelector("details.list-options");
  if (listOptions) {
    document.addEventListener("click", function (e) {
      if (listOptions.open && !listOptions.contains(e.target)) { listOptions.open = false; }
    });
    listOptions.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && listOptions.open) {
        listOptions.open = false;
        listOptions.querySelector("summary").focus();
      }
    });
  }

  // Filters apply as soon as a menu changes (the Apply button still works without scripts).
  document.querySelectorAll("form[data-autosubmit] select, form[data-autosubmit] input[type=checkbox]").forEach(function (s) {
    s.addEventListener("change", function () {
      if (s.form.requestSubmit) { s.form.requestSubmit(); } else { s.form.submit(); }  // Safari before 16
    });
  });

  document.querySelectorAll("form[data-custom-reason]").forEach(function (form) {
    var reason = form.elements.reason_code;
    if (!reason) { return; }
    var note = form.elements.reason_text;
    var label = form.querySelector("[data-custom-reason-label]");
    function syncReason() {
      var custom = reason.value === "other";
      note.required = custom;
      note.setCustomValidity(custom && note.value && !note.value.trim() ? "Enter the reason for this update." : "");
      label.textContent = custom ? "Details (required)" : "Details (optional)";
    }
    reason.addEventListener("change", syncReason);
    note.addEventListener("input", syncReason);
    syncReason();
  });
  var formError = document.querySelector("[data-job-form-error]");
  if (formError) { formError.focus(); }

  // Keyboard: j/k move through rows, Enter or o opens, / searches, ? shows help.
  var rows = Array.prototype.slice.call(document.querySelectorAll("table.grid[data-rows] tbody tr"));
  var current = -1;

  function typing(el) {
    return el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA" || el.isContentEditable);
  }
  function focusRow(i) {
    if (!rows.length) { return; }
    i = Math.max(0, Math.min(rows.length - 1, i));
    if (rows[current]) { rows[current].classList.remove("is-focused"); }
    current = i;
    rows[current].classList.add("is-focused");
    rows[current].scrollIntoView({ block: "nearest" });
    var link = rows[current].querySelector("a");
    if (link) { link.focus({ preventScroll: true }); }
  }

  document.addEventListener("keydown", function (e) {
    if (e.metaKey || e.ctrlKey || e.altKey) { return; }
    if (document.querySelector("dialog[open]")) { return; }
    if (typing(e.target)) { return; }
    if (e.key === "j" || e.key === "k") {
      if (rows.length) {
        focusRow(e.key === "j" ? current + 1 : (current < 0 ? 0 : current - 1));
        e.preventDefault();
      } else {
        var step = document.querySelector(e.key === "j" ? 'a[rel="next"]' : 'a[rel="prev"]');
        if (step) { window.location.href = step.href; e.preventDefault(); }
      }
    }
    else if ((e.key === "o") && rows[current]) {
      var a = rows[current].querySelector("a");
      if (a) { window.location.href = a.href; }
    }
    else if (e.key === "/") {
      var q = document.getElementById("find-q") || document.getElementById("find-main") || document.getElementById("q");
      if (q) { q.focus(); q.select(); e.preventDefault(); }
    }
    else if (e.key === "?") {
      var d = document.getElementById("shortcuts");
      if (d && d.showModal) { d.showModal(); e.preventDefault(); }
    }
  });
})();
