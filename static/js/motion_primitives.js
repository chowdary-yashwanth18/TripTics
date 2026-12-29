/* ==========================================================================
   TripTics MotionPrimitives (static/js/motion_primitives.js)
   Reusable GPU-accelerated motion primitives adapted for TripTics:
   - FadeIn(el, delayMs)
   - StaggerContainer(containerEl, itemSelector, stepMs)
   - AnimatedCard(el)
   - SharedLayoutIndicator(groupEl, activeSelector)
   - ShimmerSkeleton(count)
   - showMotionToast(message, variant)
   ========================================================================== */
(function (global) {
    "use strict";

    var prefersReduced = Boolean(
        global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches
    );

    function FadeIn(el, delayMs) {
        if (!el) return;
        if (prefersReduced) {
            el.style.opacity = "1";
            el.style.transform = "none";
            return;
        }
        el.classList.add("tt-fade-item");
        if (typeof delayMs === "number") {
            el.style.setProperty("--tt-delay", Math.min(450, Math.max(0, delayMs)) + "ms");
        }
        global.requestAnimationFrame(function () {
            el.classList.add("is-visible");
        });
    }

    function StaggerContainer(containerEl, itemSelector, stepMs) {
        if (!containerEl) return;
        var items = Array.prototype.slice.call(
            containerEl.querySelectorAll(itemSelector || ":scope > *")
        );
        if (!items.length) return;
        var step = typeof stepMs === "number" ? stepMs : 50;

        if (prefersReduced || !("IntersectionObserver" in global)) {
            items.forEach(function (item, idx) {
                FadeIn(item, idx * step);
            });
            return;
        }

        var obs = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (!entry.isIntersecting) return;
                var idx = Number(entry.target.dataset.ttStaggerIdx || 0);
                FadeIn(entry.target, Math.min(8, idx) * step);
                obs.unobserve(entry.target);
            });
        }, { threshold: 0.05, rootMargin: "0px 0px -16px 0px" });

        items.forEach(function (item, idx) {
            if (item.dataset.ttMotionBound) return;
            item.dataset.ttMotionBound = "1";
            item.classList.add("tt-fade-item");
            item.dataset.ttStaggerIdx = String(idx % 9);
            obs.observe(item);
        });
    }

    function AnimatedCard(el) {
        if (!el || el.dataset.ttCardBound) return;
        if (el.querySelector(".modal, .dropdown-menu")) return;
        el.dataset.ttCardBound = "1";
        el.classList.add("tt-animated-card");
    }

    function SharedLayoutIndicator(groupEl, activeSelector) {
        if (!groupEl || groupEl.dataset.ttGlideBound) return;
        groupEl.dataset.ttGlideBound = "1";
        groupEl.classList.add("tt-glide-host");

        var pill = document.createElement("span");
        pill.className = "tt-glide-indicator";
        pill.setAttribute("aria-hidden", "true");
        groupEl.insertBefore(pill, groupEl.firstChild);

        function sync() {
            var active = groupEl.querySelector(activeSelector || ".is-selected, .active, .btn-primary");
            if (!active) {
                pill.style.opacity = "0";
                return;
            }
            pill.style.opacity = "1";
            pill.style.width = active.offsetWidth + "px";
            pill.style.height = active.offsetHeight + "px";
            pill.style.transform = "translate3d(" + active.offsetLeft + "px, " + active.offsetTop + "px, 0)";
        }

        groupEl.addEventListener("click", function () {
            global.setTimeout(sync, 16);
        });
        global.addEventListener("resize", sync, { passive: true });
        global.requestAnimationFrame(sync);
        return { sync: sync };
    }

    function ShimmerSkeleton(count) {
        var n = Math.max(1, Math.min(6, Number(count || 3)));
        var cards = [];
        for (var i = 0; i < n; i++) {
            cards.push(
                '<div class="col">' +
                    '<div class="rounded-3 border bg-light p-3 h-100">' +
                        '<div class="tt-skeleton-box mb-3" style="height: 112px; width: 100%;"></div>' +
                        '<div class="tt-skeleton-box mb-2" style="height: 18px; width: 68%;"></div>' +
                        '<div class="tt-skeleton-box mb-2" style="height: 13px; width: 88%;"></div>' +
                        '<div class="tt-skeleton-box" style="height: 30px; width: 52%;"></div>' +
                    "</div>" +
                "</div>"
            );
        }
        return cards.join("");
    }

    function showMotionToast(message, variant) {
        if (!message) return;
        var toast = document.createElement("div");
        toast.className = "tt-motion-toast";
        var icon = variant === "error"
            ? '<i class="bi bi-exclamation-circle-fill text-danger me-2"></i>'
            : '<i class="bi bi-check-circle-fill text-info me-2"></i>';
        toast.innerHTML = icon + "<span></span>";
        toast.querySelector("span").textContent = message;
        document.body.appendChild(toast);
        global.requestAnimationFrame(function () {
            toast.classList.add("is-shown");
        });
        global.setTimeout(function () {
            toast.classList.remove("is-shown");
            global.setTimeout(function () {
                if (toast.parentNode) toast.parentNode.removeChild(toast);
            }, 300);
        }, 3200);
    }

    function mountAmbientGlows() {
        var targets = document.querySelectorAll("#smartStaysCard, #planner-form-card, .nx-workspace-wrap");
        targets.forEach(function (host) {
            if (host.dataset.ttGlowBound) return;
            host.dataset.ttGlowBound = "1";
            host.classList.add("tt-ambient-host");
            var layer = document.createElement("span");
            layer.className = "tt-ambient-layer";
            layer.setAttribute("aria-hidden", "true");
            var g1 = document.createElement("span");
            g1.className = "tt-ambient-glow is-indigo";
            var g2 = document.createElement("span");
            g2.className = "tt-ambient-glow is-cyan";
            layer.appendChild(g2);
            layer.appendChild(g1);
            host.insertBefore(layer, host.firstChild);
        });
    }

    function autoBindAll() {
        mountAmbientGlows();

        // Bind AnimatedCard on interactive cards cleanly without touching modal containers
        document.querySelectorAll(".glass-card, .card.shadow-sm, #smartStaysList .col > div, .tt-day-card").forEach(AnimatedCard);

        // Stagger lists cleanly at 50ms intervals
        StaggerContainer(document.getElementById("smartStaysList"), ".col", 50);
        StaggerContainer(document.getElementById("itineraryLeftCol"), ".tt-day-card", 50);
        StaggerContainer(document.getElementById("itineraryRightCol"), ".tt-day-card", 50);
        StaggerContainer(document.getElementById("on-trip-expenses-list"), ".list-group-item", 50);

        // Shared gliding pill indicator on segmented tabs
        document.querySelectorAll(".btn-group[role='group']").forEach(function (grp) {
            SharedLayoutIndicator(grp, ".is-selected, .btn-primary, .active");
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", autoBindAll);
    } else {
        autoBindAll();
    }

    global.TripTicsMotion = {
        FadeIn: FadeIn,
        StaggerContainer: StaggerContainer,
        AnimatedCard: AnimatedCard,
        SharedLayoutIndicator: SharedLayoutIndicator,
        ShimmerSkeleton: ShimmerSkeleton,
        showMotionToast: showMotionToast,
        refresh: autoBindAll
    };
})(window);
