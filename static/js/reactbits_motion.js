/* ==========================================================================
   TripTics React Bits Lively Motion & Canvas Engine (reactbits_motion.js)
   - Animated Backdrops: Aurora, Threads, Particles, FlightArcs
   - Interactive Components: RotatingText, 3D TiltedCard, SpotlightCard,
     MagneticButton, ClickSpark, BlurText, CountUp, ScrollReveal & RouteLoader
   ========================================================================== */
(function () {
    "use strict";

    var prefersReduced = Boolean(
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
    var isCoarsePointer = Boolean(
        window.matchMedia && window.matchMedia("(pointer: coarse)").matches
    );

    if (!prefersReduced) {
        document.documentElement.classList.add("rb-js");
    }

    function onReady(fn) {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", fn);
        } else {
            fn();
        }
    }

    /* ── 1. Top Scroll Progress & Navbar Scroll Polish ── */
    function initScrollChrome() {
        var bar = document.getElementById("rbScrollProgressBar");
        var nav = document.querySelector(".navbar");
        if (!bar && !nav) return;

        function update() {
            var scrollTop = window.pageYOffset || document.documentElement.scrollTop || 0;
            if (nav) nav.classList.toggle("is-scrolled", scrollTop > 14);
            if (bar) {
                var docH = document.documentElement.scrollHeight - window.innerHeight;
                var pct = docH > 0 ? Math.min(100, Math.max(0, (scrollTop / docH) * 100)) : 0;
                bar.style.width = pct.toFixed(1) + "%";
            }
        }
        window.addEventListener("scroll", update, { passive: true });
        update();
    }

    /* ── 2. React Bits BlurText Headline Entrance ── */
    function initBlurText() {
        if (prefersReduced) return;
        document.querySelectorAll("[data-rb-blur-text]").forEach(function (el) {
            if (el.dataset.rbBlurDone) return;
            el.dataset.rbBlurDone = "1";
            // Skip BlurText mutation if heading has gradient-clip text or RotatingText markup
            if (el.classList.contains("gradient-text") || el.querySelector("[data-rb-rotate-words]")) return;

            var rawHtml = el.innerHTML;
            var lines = rawHtml.split(/<br\s*\/?>/i);
            var wordIdx = 0;
            var built = lines.map(function (lineHtml) {
                var tmp = document.createElement("span");
                tmp.innerHTML = lineHtml;
                var plain = (tmp.textContent || "").trim();
                if (!plain) return "";
                return plain.split(/\s+/).map(function (word) {
                    var delay = Math.min(580, wordIdx * 55);
                    wordIdx += 1;
                    var span = document.createElement("span");
                    span.className = "rb-blur-word";
                    span.style.setProperty("--rb-delay", delay + "ms");
                    span.textContent = word;
                    return span.outerHTML;
                }).join(" ");
            }).join("<br>");

            if (built) {
                el.setAttribute("aria-label", (el.textContent || "").replace(/\s+/g, " ").trim());
                el.innerHTML = built;
            }
        });
    }

    /* ── 3. React Bits RotatingText ── */
    function initRotatingText() {
        if (prefersReduced) return;
        document.querySelectorAll("[data-rb-rotate-words]").forEach(function (el) {
            if (el.dataset.rbRotBound) return;
            el.dataset.rbRotBound = "1";

            var words = (el.getAttribute("data-rb-rotate-words") || "")
                .split("|")
                .map(function (w) { return w.trim(); })
                .filter(Boolean);
            if (words.length < 2) return;

            var idx = 0;
            window.setInterval(function () {
                if (document.hidden) return;
                el.classList.add("is-exiting");
                window.setTimeout(function () {
                    idx = (idx + 1) % words.length;
                    el.textContent = words[idx];
                    el.classList.remove("is-exiting");
                    el.classList.add("is-entering");
                    // Force reflow before settling in place
                    void el.offsetWidth;
                    el.classList.remove("is-entering");
                }, 260);
            }, 2500);
        });
    }

    /* ── 4. React Bits SpotlightCard ── */
    function initSpotlightCards() {
        var selector = "[data-rb-spotlight], .glass-card, .nx-glass-card, .editorial-cream-card, .nx-rec-panel, .nx-insight-card, .rb-cap-card";
        document.querySelectorAll(selector).forEach(function (card) {
            if (card.querySelector(".modal, .dropdown-menu")) return;
            if (!card.hasAttribute("data-rb-spotlight")) {
                card.setAttribute("data-rb-spotlight", "1");
            }
            if (card.dataset.rbSpotBound) return;
            card.dataset.rbSpotBound = "1";

            card.addEventListener("pointermove", function (e) {
                if (isCoarsePointer) return;
                var rect = card.getBoundingClientRect();
                card.style.setProperty("--rb-sx", (e.clientX - rect.left).toFixed(1) + "px");
                card.style.setProperty("--rb-sy", (e.clientY - rect.top).toFixed(1) + "px");
                card.style.setProperty("--rb-spot-opacity", "1");
            }, { passive: true });

            card.addEventListener("pointerleave", function () {
                card.style.setProperty("--rb-spot-opacity", "0");
            });
        });
    }

    /* ── 5. React Bits 3D TiltedCard ── */
    function initTiltedCards() {
        if (prefersReduced || isCoarsePointer) return;
        document.querySelectorAll("[data-rb-tilt]").forEach(function (card) {
            if (card.querySelector(".modal, .dropdown-menu") || card.dataset.rbTiltBound) return;
            card.dataset.rbTiltBound = "1";
            var maxTilt = Math.min(7, Number(card.getAttribute("data-rb-tilt-max") || 4.5));

            card.addEventListener("pointermove", function (e) {
                var rect = card.getBoundingClientRect();
                var nx = ((e.clientX - rect.left) / Math.max(1, rect.width) - 0.5) * 2;
                var ny = ((e.clientY - rect.top) / Math.max(1, rect.height) - 0.5) * 2;
                var rx = (-ny * maxTilt).toFixed(2);
                var ry = (nx * maxTilt).toFixed(2);
                card.style.transform = "perspective(950px) rotateX(" + rx + "deg) rotateY(" + ry + "deg) translateY(-3px)";
            }, { passive: true });

            card.addEventListener("pointerleave", function () {
                card.style.transform = "";
            });
        });
    }

    /* ── 6. React Bits MagneticButton ── */
    function initMagneticButtons() {
        if (prefersReduced || isCoarsePointer) return;
        document.querySelectorAll("[data-rb-magnetic]").forEach(function (btn) {
            if (btn.dataset.rbMagBound) return;
            btn.dataset.rbMagBound = "1";
            var strength = Math.min(9, Number(btn.getAttribute("data-rb-strength") || 6));

            btn.addEventListener("pointermove", function (e) {
                var rect = btn.getBoundingClientRect();
                var dx = ((e.clientX - rect.left) / Math.max(1, rect.width) - 0.5) * 2;
                var dy = ((e.clientY - rect.top) / Math.max(1, rect.height) - 0.5) * 2;
                btn.style.transform = "translate3d(" + (dx * strength).toFixed(1) + "px, " + (dy * strength).toFixed(1) + "px, 0)";
            }, { passive: true });

            btn.addEventListener("pointerleave", function () {
                btn.style.transform = "";
            });
        });
    }

    /* ── 7. React Bits ClickSpark Burst ── */
    function initClickSparks() {
        if (prefersReduced || isCoarsePointer) return;
        var canvas = document.createElement("canvas");
        canvas.className = "rb-spark-canvas";
        canvas.setAttribute("aria-hidden", "true");
        document.body.appendChild(canvas);
        var ctx = canvas.getContext("2d");
        if (!ctx) return;

        var dpr = Math.min(1.5, window.devicePixelRatio || 1);
        var w = 1, h = 1;
        function resize() {
            w = window.innerWidth;
            h = window.innerHeight;
            canvas.width = Math.round(w * dpr);
            canvas.height = Math.round(h * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        resize();
        window.addEventListener("resize", resize);

        var sparks = [];
        var running = false;
        var colors = ["#C49A52", "#4F46E5", "#22D3EE", "#F472B6"];

        function tick(now) {
            ctx.clearRect(0, 0, w, h);
            var alive = [];
            for (var i = 0; i < sparks.length; i++) {
                var sp = sparks[i];
                var age = (now - sp.born) / sp.dur;
                if (age >= 1) continue;
                var dist = age * sp.dist;
                var len = Math.max(2, (1 - age) * 9);
                var x1 = sp.x + Math.cos(sp.ang) * dist;
                var y1 = sp.y + Math.sin(sp.ang) * dist;
                var x2 = sp.x + Math.cos(sp.ang) * (dist + len);
                var y2 = sp.y + Math.sin(sp.ang) * (dist + len);
                ctx.beginPath();
                ctx.moveTo(x1, y1);
                ctx.lineTo(x2, y2);
                ctx.strokeStyle = sp.color;
                ctx.globalAlpha = 1 - age;
                ctx.lineWidth = 2;
                ctx.lineCap = "round";
                ctx.stroke();
                alive.push(sp);
            }
            ctx.globalAlpha = 1;
            sparks = alive;
            if (sparks.length) {
                window.requestAnimationFrame(tick);
            } else {
                running = false;
            }
        }

        document.addEventListener("pointerdown", function (e) {
            if (!e.target || !e.target.closest("button, a, .editorial-vibe-chip, .rb-dest-tile, .nx-vibe-mini")) return;
            var now = performance.now();
            var count = 8;
            for (var k = 0; k < count; k++) {
                sparks.push({
                    x: e.clientX,
                    y: e.clientY,
                    ang: (Math.PI * 2 * k) / count + (Math.random() - 0.5) * 0.25,
                    dist: 24 + Math.random() * 14,
                    dur: 320,
                    born: now,
                    color: colors[k % colors.length]
                });
            }
            if (!running) {
                running = true;
                window.requestAnimationFrame(tick);
            }
        }, { passive: true });
    }

    /* ── 8. React Bits CountUp KPIs ── */
    function animateCountEl(el) {
        if (el.dataset.rbCountDone) return;
        el.dataset.rbCountDone = "1";
        var raw = (el.textContent || "").trim();
        var match = raw.match(/^([^0-9-]*)(-?[\d,]+(?:\.\d+)?)(.*)$/);
        if (!match) return;

        var prefix = match[1] || "";
        var numStr = match[2].replace(/,/g, "");
        var suffix = match[3] || "";
        var target = Number(numStr);
        if (!isFinite(target) || target === 0) return;

        var decimals = numStr.indexOf(".") >= 0 ? numStr.split(".")[1].length : 0;
        var hasComma = match[2].indexOf(",") >= 0;
        var duration = 850;
        var startTs = null;

        function tick(ts) {
            if (!startTs) startTs = ts;
            var p = Math.min(1, (ts - startTs) / duration);
            var eased = 1 - Math.pow(1 - p, 3);
            var val = target * eased;
            var formatted = decimals > 0 ? val.toFixed(decimals) : String(Math.round(val));
            if (hasComma) {
                var parts = formatted.split(".");
                parts[0] = Number(parts[0]).toLocaleString("en-IN");
                formatted = parts.join(".");
            }
            el.textContent = prefix + formatted + suffix;
            if (p < 1) {
                window.requestAnimationFrame(tick);
            } else {
                el.textContent = raw;
            }
        }
        window.requestAnimationFrame(tick);
    }

    function initCountUps() {
        var els = document.querySelectorAll("[data-rb-countup]");
        if (!els.length || prefersReduced) return;
        if (!("IntersectionObserver" in window)) {
            els.forEach(animateCountEl);
            return;
        }
        var obs = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (entry.isIntersecting) {
                    animateCountEl(entry.target);
                    obs.unobserve(entry.target);
                }
            });
        }, { threshold: 0.25 });
        els.forEach(function (el) { obs.observe(el); });
    }

    /* ── 9. React Bits ScrollReveal ── */
    function initScrollReveal() {
        var items = document.querySelectorAll("[data-rb-reveal]");
        if (!items.length || prefersReduced || !("IntersectionObserver" in window)) {
            items.forEach(function (el) { el.classList.add("is-revealed"); });
            return;
        }
        var obs = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (entry.isIntersecting) {
                    entry.target.classList.add("is-revealed");
                    obs.unobserve(entry.target);
                }
            });
        }, { threshold: 0.08, rootMargin: "0px 0px -24px 0px" });

        items.forEach(function (el, idx) {
            if (!el.style.getPropertyValue("--rb-stagger")) {
                el.style.setProperty("--rb-stagger", Math.min(280, (idx % 6) * 45) + "ms");
            }
            obs.observe(el);
        });
    }

    /* ── 10. Animated Backgrounds: Aurora + FlightArcs + Threads + Particles ── */
    function mountBackgroundCanvas(host) {
        if (prefersReduced || host.dataset.rbCanvasMounted) return;
        host.dataset.rbCanvasMounted = "1";

        var mode = (host.getAttribute("data-rb-bg") || "aurora-indigo").toLowerCase();
        var isFixed = host.getAttribute("data-rb-fixed") === "1";

        var canvas = document.createElement("canvas");
        canvas.className = "rb-bg-canvas" + (isFixed ? " is-fixed" : "");
        canvas.setAttribute("aria-hidden", "true");
        canvas.style.position = isFixed ? "fixed" : "absolute";
        canvas.style.inset = "0";
        canvas.style.pointerEvents = "none";
        canvas.style.zIndex = "0";
        host.insertBefore(canvas, host.firstChild);

        var ctx = canvas.getContext("2d");
        if (!ctx) return;

        var dpr = Math.min(1.5, window.devicePixelRatio || 1);
        var w = 1, h = 1;
        var pointerX = 0.5, pointerY = 0.5;
        var isVisible = true;
        var lastDraw = 0;

        var particles = [];
        var particleCount = mode.indexOf("particles") >= 0 ? (isFixed ? 58 : 38) : (mode === "aurora-warm" ? 28 : 0);
        for (var i = 0; i < particleCount; i++) {
            particles.push({
                x: Math.random(),
                y: Math.random(),
                vx: (Math.random() - 0.5) * 0.00045,
                vy: (Math.random() - 0.5) * 0.00045,
                r: 0.9 + Math.random() * 1.6,
                a: 0.35 + Math.random() * 0.55,
                hue: mode === "aurora-warm"
                    ? (i % 3 === 0 ? "229, 190, 115" : (i % 3 === 1 ? "56, 189, 248" : "255, 255, 255"))
                    : (i % 3 === 0 ? "34, 211, 238" : (i % 3 === 1 ? "168, 85, 247" : "229, 190, 115"))
            });
        }

        function resize() {
            var cw = isFixed ? window.innerWidth : Math.max(1, host.clientWidth);
            var ch = isFixed ? window.innerHeight : Math.max(1, host.clientHeight);
            if (Math.abs(w - cw) < 2 && Math.abs(h - ch) < 2) return;
            w = cw;
            h = ch;
            canvas.width = Math.round(cw * dpr);
            canvas.height = Math.round(ch * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        resize();

        if ("ResizeObserver" in window && !isFixed) {
            new ResizeObserver(resize).observe(host);
        } else {
            window.addEventListener("resize", resize);
        }

        if (!isCoarsePointer) {
            host.addEventListener("pointermove", function (e) {
                var rect = isFixed ? { left: 0, top: 0, width: w, height: h } : host.getBoundingClientRect();
                pointerX = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
                pointerY = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height)));
            }, { passive: true });
        }

        if ("IntersectionObserver" in window && !isFixed) {
            new IntersectionObserver(function (entries) {
                isVisible = Boolean(entries[0] && entries[0].isIntersecting);
            }, { threshold: 0.01 }).observe(host);
        }

        function drawAurora(t, palette) {
            for (var b = 0; b < palette.length; b++) {
                var col = palette[b];
                var cx = w * (0.22 + b * 0.28 + Math.sin(t * 0.28 + b * 2.1) * 0.16 + (pointerX - 0.5) * 0.09);
                var cy = h * (0.28 + (b % 2) * 0.36 + Math.cos(t * 0.24 + b * 1.6) * 0.16 + (pointerY - 0.5) * 0.07);
                var rad = Math.max(w, h) * (0.45 + b * 0.07);
                var grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, rad);
                grad.addColorStop(0, col);
                grad.addColorStop(1, "rgba(0,0,0,0)");
                ctx.fillStyle = grad;
                ctx.fillRect(0, 0, w, h);
            }
        }

        function drawFlightArcs(t) {
            var arcs = [
                { x1: 0.08, y1: 0.78, cx: 0.34, cy: 0.18, x2: 0.62, y2: 0.42, speed: 0.18 },
                { x1: 0.22, y1: 0.86, cx: 0.56, cy: 0.22, x2: 0.92, y2: 0.55, speed: 0.14 }
            ];
            for (var a = 0; a < arcs.length; a++) {
                var arc = arcs[a];
                var sx = arc.x1 * w, sy = arc.y1 * h;
                var qx = arc.cx * w + (pointerX - 0.5) * 30;
                var qy = arc.cy * h + (pointerY - 0.5) * 20;
                var ex = arc.x2 * w, ey = arc.y2 * h;

                ctx.save();
                ctx.setLineDash([5, 7]);
                ctx.lineDashOffset = -t * 18;
                ctx.beginPath();
                ctx.moveTo(sx, sy);
                ctx.quadraticCurveTo(qx, qy, ex, ey);
                ctx.strokeStyle = a === 0 ? "rgba(196, 154, 82, 0.35)" : "rgba(79, 70, 229, 0.26)";
                ctx.lineWidth = 1.4;
                ctx.stroke();
                ctx.restore();

                // Moving starlight beacon along curve
                var p = (t * arc.speed + a * 0.45) % 1;
                var ip = 1 - p;
                var bx = ip * ip * sx + 2 * ip * p * qx + p * p * ex;
                var by = ip * ip * sy + 2 * ip * p * qy + p * p * ey;
                var glow = ctx.createRadialGradient(bx, by, 0, bx, by, 10);
                glow.addColorStop(0, "rgba(196, 154, 82, 0.95)");
                glow.addColorStop(1, "rgba(196, 154, 82, 0)");
                ctx.fillStyle = glow;
                ctx.beginPath();
                ctx.arc(bx, by, 10, 0, Math.PI * 2);
                ctx.fill();
            }
        }

        function drawThreads(t) {
            var lineCount = 9;
            ctx.lineWidth = 1.45;
            for (var l = 0; l < lineCount; l++) {
                var ratio = l / (lineCount - 1);
                var baseY = h * (0.18 + ratio * 0.64) + (pointerY - 0.5) * 28;
                ctx.beginPath();
                var alpha = 0.14 + (1 - Math.abs(ratio - 0.5) * 1.4) * 0.22;
                ctx.strokeStyle = l % 2 === 0
                    ? "rgba(216, 180, 254, " + alpha.toFixed(2) + ")"
                    : "rgba(56, 189, 248, " + alpha.toFixed(2) + ")";
                var step = Math.max(16, Math.floor(w / 28));
                for (var x = 0; x <= w + step; x += step) {
                    var nx = x / Math.max(1, w);
                    var wave = Math.sin(nx * 5.2 + t * 0.9 + l * 0.65) * (16 + ratio * 18)
                             + Math.cos(nx * 3.1 - t * 0.55 + l) * 11;
                    var y = baseY + wave;
                    if (x === 0) ctx.moveTo(x, y);
                    else ctx.lineTo(x, y);
                }
                ctx.stroke();
            }
        }

        function drawParticles(isLightSurface) {
            for (var i = 0; i < particles.length; i++) {
                var p = particles[i];
                p.x += p.vx;
                p.y += p.vy;
                if (p.x < 0) p.x += 1;
                if (p.x > 1) p.x -= 1;
                if (p.y < 0) p.y += 1;
                if (p.y > 1) p.y -= 1;

                var px = p.x * w + (pointerX - 0.5) * 18;
                var py = p.y * h + (pointerY - 0.5) * 18;

                ctx.beginPath();
                ctx.arc(px, py, p.r, 0, Math.PI * 2);
                ctx.fillStyle = "rgba(" + p.hue + ", " + (isLightSurface ? p.a * 0.55 : p.a * 0.85).toFixed(2) + ")";
                ctx.fill();

                for (var j = i + 1; j < particles.length; j++) {
                    var q = particles[j];
                    var qx = q.x * w + (pointerX - 0.5) * 18;
                    var qy = q.y * h + (pointerY - 0.5) * 18;
                    var dx = px - qx;
                    var dy = py - qy;
                    var d2 = dx * dx + dy * dy;
                    if (d2 < 14000) {
                        var lineAlpha = (1 - d2 / 14000) * (isLightSurface ? 0.14 : 0.22);
                        ctx.beginPath();
                        ctx.moveTo(px, py);
                        ctx.lineTo(qx, qy);
                        ctx.strokeStyle = "rgba(" + p.hue + ", " + lineAlpha.toFixed(3) + ")";
                        ctx.lineWidth = 0.85;
                        ctx.stroke();
                    }
                }
            }
        }

        function frame(now) {
            window.requestAnimationFrame(frame);
            if (!isVisible || document.hidden) return;
            if (now - lastDraw < 30) return;
            lastDraw = now;

            var t = now * 0.001;
            ctx.clearRect(0, 0, w, h);

            if (mode === "aurora-warm") {
                drawAurora(t, [
                    "rgba(14, 165, 233, 0.16)",
                    "rgba(139, 92, 246, 0.16)",
                    "rgba(229, 190, 115, 0.14)"
                ]);
                drawThreads(t);
                drawParticles(false);
            } else if (mode === "aurora-indigo") {
                drawAurora(t, [
                    "rgba(79, 70, 229, 0.18)",
                    "rgba(14, 165, 233, 0.16)",
                    "rgba(139, 92, 246, 0.15)"
                ]);
            } else if (mode === "threads") {
                drawAurora(t, [
                    "rgba(168, 85, 247, 0.22)",
                    "rgba(56, 189, 248, 0.14)"
                ]);
                drawThreads(t);
            } else if (mode === "particles-dark") {
                drawAurora(t, [
                    "rgba(34, 211, 238, 0.13)",
                    "rgba(168, 85, 247, 0.14)"
                ]);
                drawParticles(false);
            } else if (mode === "particles-light") {
                drawAurora(t, [
                    "rgba(79, 70, 229, 0.16)",
                    "rgba(14, 165, 233, 0.14)"
                ]);
                drawParticles(true);
            }
        }
        window.requestAnimationFrame(frame);
    }

    function initBackgrounds() {
        document.querySelectorAll("[data-rb-bg]").forEach(mountBackgroundCanvas);
    }

    /* ── 11. Luxury Route Submission Loader ── */
    function initRouteLoader() {
        var loader = document.getElementById("rbRouteLoader");
        if (!loader) return;
        var msgEl = document.getElementById("rbLoaderMsg");

        window.addEventListener("pageshow", function () {
            loader.classList.remove("is-active");
        });

        document.addEventListener("submit", function (e) {
            var form = e.target;
            if (!form || e.defaultPrevented) return;
            var action = (form.getAttribute("action") || "").toLowerCase();
            if (action.indexOf("planner") < 0 && action.indexOf("hotels") < 0 && form.id !== "hotelSearchForm") return;

            if (msgEl) {
                msgEl.textContent = action.indexOf("hotels") >= 0
                    ? "Discovering verified stays, ratings & live booking apps..."
                    : "Curating verified routes, attractions, stays & budget telemetry...";
            }
            loader.classList.add("is-active");
        });
    }

    onReady(function () {
        initScrollChrome();
        initRotatingText();
        initBlurText();
        initSpotlightCards();
        initTiltedCards();
        initMagneticButtons();
        initClickSparks();
        initCountUps();
        initScrollReveal();
        initBackgrounds();
        initRouteLoader();
    });
})();
