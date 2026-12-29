/* ==========================================================================
   TripTics Intelligent Location Autocomplete Widget
   - Queries /api/locations/autocomplete (real geographic dataset + aliases)
   - Debounced input, keyboard navigation (ArrowUp/ArrowDown/Enter/Escape),
     mobile-friendly tap rows, loading/empty states, duplicate prevention
   - Stores canonical location ID on hidden companion input when available
   ========================================================================== */
(function () {
    "use strict";

    function attachAutocomplete(input) {
        if (!input || input.dataset.acBound === "1") return;
        input.dataset.acBound = "1";
        input.setAttribute("autocomplete", "off");
        input.removeAttribute("list"); // Override native browser datalist when enhanced

        var kind = input.getAttribute("data-autocomplete") || "all";
        var parent = input.parentElement;
        if (parent && window.getComputedStyle(parent).position === "static") {
            parent.style.position = "relative";
        }

        var hiddenId = document.createElement("input");
        hiddenId.type = "hidden";
        hiddenId.name = (input.name || "location") + "_id";
        hiddenId.value = "";
        input.insertAdjacentElement("afterend", hiddenId);

        var menu = document.createElement("div");
        menu.className = "tt-ac-menu d-none";
        menu.setAttribute("role", "listbox");
        input.insertAdjacentElement("afterend", menu);

        var items = [];
        var activeIdx = -1;
        var debounceTimer = null;
        var lastReqToken = 0;
        var acAbortCtrl = null;

        function closeMenu() {
            menu.classList.add("d-none");
            activeIdx = -1;
        }

        function pickItem(item) {
            if (!item) return;
            input.value = item.name;
            hiddenId.value = item.canonical_id || item.id || "";
            input.dataset.locationId = hiddenId.value;
            closeMenu();
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.dispatchEvent(new CustomEvent("triptics:location-selected", { detail: item, bubbles: true }));
        }

        function renderState(html) {
            menu.innerHTML = html;
            menu.classList.remove("d-none");
        }

        function highlightActive() {
            var rows = menu.querySelectorAll(".tt-ac-item");
            rows.forEach(function (row, idx) {
                row.classList.toggle("is-active", idx === activeIdx);
            });
        }

        function renderResults(list) {
            items = list || [];
            activeIdx = -1;
            if (!items.length) {
                renderState("<div class='tt-ac-status text-muted'>No matching locations found in TripTics directory.</div>");
                return;
            }
            var html = items.map(function (it, idx) {
                var badge = it.kind || "Location";
                return (
                    "<button type='button' class='tt-ac-item' data-idx='" + idx + "' role='option'>" +
                    "<div class='tt-ac-main'><strong>" + escapeHtml(it.name) + "</strong>" +
                    "<span class='tt-ac-badge'>" + escapeHtml(badge) + "</span></div>" +
                    (it.subtitle ? "<div class='tt-ac-sub'>" + escapeHtml(it.subtitle) + "</div>" : "") +
                    "</button>"
                );
            }).join("");
            renderState(html);
            menu.querySelectorAll(".tt-ac-item").forEach(function (btn) {
                btn.addEventListener("mousedown", function (e) {
                    e.preventDefault();
                    var idx = parseInt(btn.getAttribute("data-idx"), 10);
                    pickItem(items[idx]);
                });
            });
        }

        function escapeHtml(s) {
            return String(s || "")
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;");
        }

        input.addEventListener("input", function () {
            hiddenId.value = "";
            var q = (input.value || "").trim();
            if (debounceTimer) clearTimeout(debounceTimer);
            if (q.length < 2) {
                closeMenu();
                return;
            }
            renderState("<div class='tt-ac-status'><span class='spinner-border spinner-border-sm me-2'></span>Searching locations...</div>");
            if (acAbortCtrl) {
                try { acAbortCtrl.abort(); } catch (e) {}
            }
            var reqToken = ++lastReqToken;
            debounceTimer = setTimeout(function () {
                acAbortCtrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
                fetch("/api/locations/autocomplete?q=" + encodeURIComponent(q) + "&kind=" + encodeURIComponent(kind) + "&limit=8", {
                    signal: acAbortCtrl ? acAbortCtrl.signal : undefined
                })
                    .then(function (r) { return r.json(); })
                    .then(function (d) {
                        if (reqToken !== lastReqToken) return;
                        renderResults((d && d.results) || []);
                    })
                    .catch(function (err) {
                        if (err && err.name === "AbortError") return;
                        if (reqToken !== lastReqToken) return;
                        renderState("<div class='tt-ac-status text-danger'>Could not load suggestions.</div>");
                    });
            }, 180);
        });

        input.addEventListener("keydown", function (e) {
            if (menu.classList.contains("d-none") || !items.length) return;
            if (e.key === "ArrowDown") {
                e.preventDefault();
                activeIdx = (activeIdx + 1) % items.length;
                highlightActive();
            } else if (e.key === "ArrowUp") {
                e.preventDefault();
                activeIdx = activeIdx <= 0 ? items.length - 1 : activeIdx - 1;
                highlightActive();
            } else if (e.key === "Enter" && activeIdx >= 0 && items[activeIdx]) {
                e.preventDefault();
                pickItem(items[activeIdx]);
            } else if (e.key === "Escape") {
                closeMenu();
            }
        });

        input.addEventListener("blur", function () {
            setTimeout(closeMenu, 180);
        });
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("[data-autocomplete]").forEach(attachAutocomplete);
    });
})();
