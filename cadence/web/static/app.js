/* LP-Workflow: progressive enhancement only. Every page works without this file.
   No dependencies, no network calls, the only thing kept is the row density, in a cookie. */
(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("js");

  // Row density is kept in a cookie (the server also reads it, so the page renders right the first
  // time). The buttons are a plain form that works without scripts; this only skips the reload.
  function applyDensity(form, v) {
    root.classList.toggle("compact-rows", v === "compact");
    form.querySelectorAll("button[name=density]").forEach(function (b) {
      b.setAttribute("aria-pressed", b.value === v ? "true" : "false");
    });
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-density-form] button[name=density]") : null;
    if (!b) { return; }
    e.preventDefault();
    try {
      document.cookie = "lpf_density=" + b.value + "; path=/; max-age=31536000; samesite=lax";
    } catch (err) { /* cookies blocked: the form still works */ }
    applyDensity(b.form, b.value);
  });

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

  // Attached files: show each chosen file with its size and let the person drop one before saving.
  // Without this the plain multi-file input still works.
  function sizeText(n) {
    return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
  }
  function initFiles(scope) {
    scope.querySelectorAll("[data-file-field]").forEach(function (field) {
      var input = field.querySelector("[data-file-input]");
      var list = field.querySelector("[data-file-list]");
      if (!input || !list || typeof DataTransfer === "undefined") { return; }
      function draw() {
        list.textContent = "";
        Array.prototype.forEach.call(input.files, function (file, index) {
          var li = document.createElement("li");
          var text = document.createElement("span");
          text.textContent = file.name + " (" + sizeText(file.size) + ")";
          var drop = document.createElement("button");
          drop.type = "button";
          drop.className = "btn btn-quiet";
          drop.textContent = "Remove";
          drop.setAttribute("aria-label", "Remove " + file.name);
          drop.addEventListener("click", function () {
            var keep = new DataTransfer();
            Array.prototype.forEach.call(input.files, function (f, i) { if (i !== index) { keep.items.add(f); } });
            input.files = keep.files;
            draw();
            input.focus();
          });
          li.appendChild(text);
          li.appendChild(drop);
          list.appendChild(li);
        });
      }
      input.addEventListener("change", draw);
      draw();
    });
  }

  function initForms(scope) {
    initFiles(scope);
    scope.querySelectorAll("form[data-custom-reason]").forEach(function (form) {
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
    var formError = scope.querySelector("[data-job-form-error]");
    if (formError) { formError.focus(); }
  }
  initForms(document);

  // A save is confirmed once: the button is spent as soon as the form is sent.
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.querySelector || !form.querySelector("[data-once]")) { return; }
    if (form.getAttribute("data-busy")) { e.preventDefault(); return; }
    form.setAttribute("data-busy", "1");
    window.setTimeout(function () {
      form.querySelectorAll("[data-once]").forEach(function (b) { b.setAttribute("aria-disabled", "true"); b.classList.add("is-disabled"); });
    }, 0);
  });

  // Review pane (wide screens): a job opens beside the list. The pane is the same server-rendered
  // partial the full job page is built from, so every link and form also works with no script.
  var split = document.querySelector("[data-review-split]");
  var pane = document.getElementById("review-pane");
  var wide = window.matchMedia("(min-width: 1024px)");
  var paneReady = !!(split && pane && window.fetch && window.history && window.history.pushState && window.URL);
  function paneRequest(href) {
    var u = new URL(href, window.location.href);
    u.searchParams.set("pane", "1");
    return u.pathname + u.search;
  }
  function fullHref(href) {
    var u = new URL(href, window.location.href);
    u.searchParams.delete("pane");
    return u.pathname + u.search;
  }
  function markSelected(rowId) {
    document.querySelectorAll("table.grid[data-rows] tbody tr").forEach(function (tr) {
      var on = tr.id === rowId;
      tr.classList.toggle("is-selected", on);
      if (on) { tr.setAttribute("aria-current", "true"); } else { tr.removeAttribute("aria-current"); }
    });
  }
  function showPane(html, focus) {
    pane.innerHTML = html;
    pane.hidden = false;
    split.classList.add("has-pane");
    initForms(pane);
    var body = pane.querySelector(".pane-body");
    markSelected(body ? body.getAttribute("data-row") : "");
    pane.scrollTop = 0;
    if (focus && !pane.querySelector("[data-job-form-error]")) {
      var title = pane.querySelector("#pane-title");
      if (title) { title.focus({ preventScroll: true }); }
    }
  }
  function closePane(push) {
    var row = pane.querySelector(".pane-body") ? pane.querySelector(".pane-body").getAttribute("data-row") : "";
    pane.hidden = true;
    pane.innerHTML = "";
    split.classList.remove("has-pane");
    markSelected("");
    if (push) { window.history.pushState({ list: true }, "", split.getAttribute("data-list-url")); }
    var link = row && document.getElementById(row) ? document.getElementById(row).querySelector("a") : null;
    if (link) { link.focus({ preventScroll: true }); }
  }
  function loadPane(href, push) {
    return window.fetch(paneRequest(href), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { return r.text().then(function (t) { return { ok: r.ok, text: t }; }); })
      .then(function (res) {
        if (!res.ok) { window.location.href = fullHref(href); return; }  // the full page explains the problem
        showPane(res.text, true);
        if (push) { window.history.pushState({ pane: true }, "", fullHref(href)); }
      })
      .catch(function () { window.location.href = fullHref(href); });
  }
  if (paneReady) {
    document.addEventListener("click", function (e) {
      var a = e.target.closest ? e.target.closest("a[data-pane-link]") : null;
      if (a && wide.matches && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        loadPane(a.href, true);
        return;
      }
      var close = e.target.closest ? e.target.closest("[data-pane-close]") : null;
      if (close) { closePane(true); }
    });
    // The whole row opens the pane. The real link stays in the row for keyboard, no-JS and new-tab use,
    // and a click on any control inside the row (link, button, checkbox, label) keeps its own job.
    document.addEventListener("click", function (e) {
      var tr = e.target.closest ? e.target.closest("table[data-rows] tbody tr") : null;
      if (!tr || !wide.matches || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) { return; }
      if (e.target.closest("a, button, input, select, textarea, label, summary, details")) { return; }
      if (window.getSelection && String(window.getSelection())) { return; }
      var link = tr.querySelector("a[data-pane-link]");
      if (link) { loadPane(link.href, true); }
    });
    pane.addEventListener("submit", function (e) {
      var form = e.target;
      e.preventDefault();
      if (form.getAttribute("data-pane-busy")) { return; }
      form.setAttribute("data-pane-busy", "1");
      var body = pane.querySelector(".pane-body");
      var rowId = body ? body.getAttribute("data-row") : "";
      window.fetch(form.getAttribute("action"), { method: "POST", body: new FormData(form), credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { return r.text().then(function (t) { return { ok: r.ok, url: r.url, text: t }; }); })
        .then(function (res) {
          if (res.text.indexOf("pane-body") === -1) { window.location.href = body ? body.getAttribute("data-full-url") : window.location.href; return; }
          showPane(res.text, true);
          if (res.ok && res.url.indexOf("/items/") !== -1) {
            window.history.pushState({ pane: true }, "", fullHref(res.url));
            var tr = rowId ? document.getElementById(rowId) : null;
            var fresh = pane.querySelector(".pane-body");
            var holder = fresh ? fresh.getAttribute("data-holder-label") : "";
            var action = fresh ? fresh.getAttribute("data-action") : "";
            if (tr) {
              tr.classList.add("is-handled");
              var holderCell = tr.querySelector(".col-holder");
              if (holderCell && holder) { holderCell.textContent = holder; }
              var next = tr.querySelector("td:last-child strong");
              if (next && action) { next.textContent = action; }
              var cell = tr.querySelector("td");
              if (cell) {
                var tag = cell.querySelector(".handled-tag");
                if (!tag) {
                  tag = document.createElement("span");
                  tag.className = "sub waiting-on handled-tag";
                  cell.appendChild(tag);
                }
                tag.textContent = holder ? "Updated. " + holder + " now. It leaves this list on refresh." : "Updated. It leaves this list on refresh.";
              }
            }
          }
        })
        .catch(function (err) { window.console.error("pane submit failed", err); form.removeAttribute("data-pane-busy"); form.submit(); });
    });
    pane.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !typing(e.target)) { closePane(true); }
    });
    window.addEventListener("popstate", function () {
      if (window.location.pathname.indexOf("/items/") === 0 && wide.matches) { loadPane(window.location.pathname + window.location.search, false); }
      else if (!pane.hidden) { closePane(false); }
    });
  }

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
      if (a) { a.click(); }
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

  // Workload board on a phone: choosing an engineer switches the lane at once. Without scripts
  // the Go button does the same with a page load.
  var laneSelect = document.querySelector("[data-lane-select]");
  if (laneSelect) {
    laneSelect.addEventListener("change", function () {
      document.querySelectorAll("section[data-lane]").forEach(function (lane) {
        lane.classList.toggle("lane-off", lane.getAttribute("data-lane") !== laneSelect.value);
      });
      try {
        var u = new URL(window.location.href);
        u.searchParams.set("lane", laneSelect.value);
        window.history.replaceState(null, "", u.pathname + u.search);
      } catch (err) { /* the picker still works */ }
    });
  }

  // Workload board: fade the right edge until the board is scrolled to the end.
  var boardEl = document.querySelector("[data-board]");
  if (boardEl && boardEl.parentElement) {
    var wrap = boardEl.parentElement;
    var edge = function () {
      wrap.classList.toggle("at-end", boardEl.scrollLeft + boardEl.clientWidth >= boardEl.scrollWidth - 4);
    };
    boardEl.addEventListener("scroll", edge, { passive: true });
    window.addEventListener("resize", edge);
    edge();
  }
  var banner = document.getElementById("board-notice");
  if (banner) { banner.focus({ preventScroll: true }); }

  // Drag a "Reviewing now" card onto another engineer's lane. Nothing moves on drop: the card's own
  // transfer form opens with that engineer chosen, and the manager still gives a reason and confirms.
  if (boardEl) {
    var dragging = null;
    var cards = boardEl.querySelectorAll("[data-card]");
    cards.forEach(function (card) {
      card.setAttribute("draggable", "true");
      card.addEventListener("dragstart", function (e) {
        dragging = card;
        card.classList.add("is-dragging");
        try { e.dataTransfer.setData("text/plain", card.getAttribute("data-job")); e.dataTransfer.effectAllowed = "move"; } catch (err) { /* ok */ }
      });
      card.addEventListener("dragend", function () {
        card.classList.remove("is-dragging");
        dragging = null;
        boardEl.querySelectorAll(".is-drop-target").forEach(function (l) { l.classList.remove("is-drop-target"); });
      });
    });
    boardEl.querySelectorAll("section[data-droppable]").forEach(function (lane) {
      lane.addEventListener("dragover", function (e) {
        if (!dragging || dragging.getAttribute("data-from") === lane.getAttribute("data-lane")) { return; }
        e.preventDefault();
        lane.classList.add("is-drop-target");
      });
      lane.addEventListener("dragleave", function (e) {
        if (!lane.contains(e.relatedTarget)) { lane.classList.remove("is-drop-target"); }
      });
      lane.addEventListener("drop", function (e) {
        lane.classList.remove("is-drop-target");
        if (!dragging || dragging.getAttribute("data-from") === lane.getAttribute("data-lane")) { return; }
        e.preventDefault();
        var card = dragging;
        var select = card.querySelector("[data-transfer-to]");
        var more = card.querySelector("details.card-more");
        if (!select || !more) { return; }
        select.value = lane.getAttribute("data-lane");
        if (select.value !== lane.getAttribute("data-lane")) { return; }
        more.open = true;
        var note = card.querySelector("[data-drop-note]");
        if (note) {
          note.textContent = "Moving to " + lane.getAttribute("data-lane-name") + ". Choose a reason, then press Transfer.";
          note.hidden = false;
        }
        var why = card.querySelector("[data-transfer-why]");
        card.scrollIntoView({ block: "nearest" });
        if (why) { why.focus(); }
      });
    });
  }

  // Verification page: say how many jobs are ticked.
  var verifyCount = document.querySelector("[data-verify-count]");
  if (verifyCount) {
    var ticks = document.querySelectorAll("[data-verify-select]");
    var showTicks = function () {
      var n = document.querySelectorAll("[data-verify-select]:checked").length;
      verifyCount.textContent = n ? n + (n === 1 ? " job" : " jobs") + " ticked." : "Tick the jobs above to include them.";
    };
    ticks.forEach(function (box) { box.addEventListener("change", showTicks); });
    showTicks();
  }
})();
