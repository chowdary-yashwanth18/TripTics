/* ==========================================================================
   TripTics Luxury Voice Concierge Controller
   - Seamless Web Speech API STT/TTS (en-IN / te-IN / hi-IN)
   - Sentence-chunked natural TTS + instant barge-in interruption
   - Hands-free page navigation (`navigate_planner` POST & `navigate_url`)
   - Cross-page panel continuity & interactive concierge cards
   ========================================================================== */
(function () {
    "use strict";

    var LANG_CONFIG = {
        "en-IN": {
            label: "English",
            placeholder: "Tap mic or ask: Plan a 3-day trip to any destination...",
            welcome: "Good day. Tell me your starting city, any destination you have in mind, duration, and companions—I will plan the trip and take you straight to your itinerary.",
            prompts: [
                "Hyderabad to Goa for 3 days with 2 friends",
                "Plan a 4-day trip to Manali under ₹20,000",
                "Suggest best destinations within ₹15,000",
                "Select the best feasible stay",
                "Best dining options"
            ]
        },
        "te-IN": {
            label: "తెలుగు",
            placeholder: "మైక్ నొక్కి ఏ ప్రదేశానికైనా ట్రిప్ చెప్పండి...",
            welcome: "నమస్కారం. మీ ప్రారంభ స్థలం, మీరు వెళ్లాలనుకునే ఏ గమ్యస్థానమైనా, రోజులు మరియు ప్రయాణికుల సంఖ్య చెప్పండి—నేను పూర్తి ప్రణాళికను సిద్ధం చేస్తాను.",
            prompts: [
                "హైదరాబాద్ నుండి గోవా 3 రోజులు",
                "అరకు 3 రోజులు 15000 బడ్జెట్ ట్రిప్",
                "మంచి హోటల్స్ చూపించు",
                "లోకల్ క్యాబ్ బుక్ చేయి"
            ]
        },
        "tenglish": {
            label: "Tenglish",
            placeholder: "Mic press chesi command cheppandi...",
            welcome: "Hi! Nenu TripTics AI. Mee starting city, destination, days and budget chepthe nenu trip plan chesi website lo open chesthanu.",
            prompts: [
                "Naku Araku trip plan cheyyi",
                "Hotels open cheyyi",
                "Trip planner lo destination Araku pettu",
                "Budget ten thousand cheyyi"
            ]
        },
        "hi-IN": {
            label: "हिन्दी",
            placeholder: "माइक दबाएं और किसी भी जगह की ट्रिप बोलें...",
            welcome: "नमस्ते। अपना शुरुआती शहर, कोई भी गंतव्य, दिन और यात्रियों की संख्या बताएं—मैं पूरी यात्रा तैयार कर दूंगा।",
            prompts: [
                "दिल्ली से मनाली 4 दिन 2 लोग",
                "जयपुर 3 दिन 18000 बजट ट्रिप",
                "सबसे अच्छा होटल बताएं",
                "स्थानीय कैब बुक करें"
            ]
        }
    };

    function getSessionId() {
        var key = "vt2_voice_session_id";
        var existing = null;
        try { existing = window.localStorage.getItem(key); } catch (e) {}
        if (existing) return existing;
        var created = "vt2_" + Math.random().toString(36).slice(2, 10);
        try { window.localStorage.setItem(key, created); } catch (e) {}
        return created;
    }

    function toBcp47Lang(lang) {
        return lang === "tenglish" ? "en-IN" : (lang || "en-IN");
    }

    function escapeHtml(str) {
        return String(str || "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function formatRichText(text) {
        var safe = escapeHtml(text || "");
        safe = safe.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
        return safe
            .split(/\n+/)
            .map(function (line) {
                var trimmed = line.trim();
                return trimmed ? "<p>" + trimmed + "</p>" : "";
            })
            .join("");
    }

    function submitPlannerForm(params) {
        if (!params) return;
        try { window.sessionStorage.setItem("vt2_panel_open", "1"); } catch (e) {}
        var form = document.createElement("form");
        form.method = "POST";
        form.action = "/planner";
        form.style.display = "none";
        var fields = {
            starting_city: params.starting_city || "Hyderabad",
            target_state: params.target_state || "Araku",
            budget_currency: params.budget_currency || "INR",
            budget: String(params.budget || 20000),
            days: String(params.days || 3),
            travelers: String(params.travelers || 2),
            outbound_transport: "any",
            return_transport: "any"
        };
        Object.keys(fields).forEach(function (k) {
            var inp = document.createElement("input");
            inp.type = "hidden";
            inp.name = k;
            inp.value = fields[k];
            form.appendChild(inp);
        });
        document.body.appendChild(form);
        form.submit();
    }

    function extractPageContext() {
        var path = window.location.pathname || "/";
        var onResults = Boolean(
            document.getElementById("floating-ai-widget") ||
            document.getElementById("ai-concierge-section")
        );
        var ctx = { path: path, on_results: onResults };
        var destInput = document.querySelector("input[name='destination'], input[name='target_state'], #target_state, #destinationInput, #destination");
        var startInput = document.querySelector("input[name='starting_city'], #starting_city, #startingCityInput");
        var budgetInput = document.querySelector("input[name='budget'], #budget, #budgetInput");
        var daysInput = document.querySelector("input[name='days'], #days, #daysInput");
        var travInput = document.querySelector("input[name='travelers'], #travelers, #travelersInput");

        if (destInput && destInput.value) ctx.destination = destInput.value.trim();
        if (startInput && startInput.value) ctx.starting_city = startInput.value.trim();
        if (budgetInput && budgetInput.value) ctx.budget = Number(budgetInput.value) || undefined;
        if (daysInput && daysInput.value) ctx.days = Number(daysInput.value) || undefined;
        if (travInput && travInput.value) ctx.travelers = Number(travInput.value) || undefined;
        return ctx;
    }

    document.addEventListener("DOMContentLoaded", function () {
        var triggerBtn = document.getElementById("vt2-trigger-btn");
        var panel = document.getElementById("vt2-panel");
        if (!triggerBtn || !panel) return;

        var closeBtn = document.getElementById("vt2-close-btn");
        var minimizeBtn = document.getElementById("vt2-minimize-btn");
        var expandBtn = document.getElementById("vt2-expand-btn");
        var expandIcon = document.getElementById("vt2-expand-icon");
        var chatModeBtn = document.getElementById("vt2-chatmode-btn");
        var statePill = document.getElementById("vt2-state-pill");
        var enginePill = document.getElementById("vt2-voice-engine-pill");
        var resetBtn = document.getElementById("vt2-reset-btn");
        var autoSpeakBtn = document.getElementById("vt2-autospeak-btn");
        var stopRecBtn = document.getElementById("vt2-stop-rec-btn");
        var recTimerEl = document.getElementById("vt2-rec-timer");
        var pauseSpeechBtn = document.getElementById("vt2-pause-speech-btn");
        var stopSpeechBtn = document.getElementById("vt2-stop-speech-btn");
        var resumeBtn = document.getElementById("vt2-resume-btn");
        var planBar = document.getElementById("vt2-plan-bar");
        var planMeta = document.getElementById("vt2-plan-meta");
        var messagesBox = document.getElementById("vt2-messages");
        var statusDot = document.getElementById("vt2-status-dot");
        var statusText = document.getElementById("vt2-status-text");
        var voiceStage = document.getElementById("vt2-voice-stage");
        var waveCanvas = document.getElementById("vt2-waveform");
        var promptsBox = document.getElementById("vt2-prompts");
        var form = document.getElementById("vt2-composer");
        var micBtn = document.getElementById("vt2-mic-btn");
        var micIcon = document.getElementById("vt2-mic-icon");
        var textInput = document.getElementById("vt2-text-input");
        var sendBtn = document.getElementById("vt2-send-btn");
        var langPills = document.querySelectorAll(".vt2-lang-pill");
        var modeBtns = document.querySelectorAll("[data-mode]");

        var voiceOrb = document.getElementById("vt2-voice-orb");
        var liveTranscriptEl = document.getElementById("vt2-live-transcript");
        var currentAbortCtrl = null;
        var currentAudioEl = null;
        var currentAudioUrl = null;
        var micAudioCtx = null;
        var micAnalyser = null;
        var micDataArr = null;
        var recTimerHandle = null;
        var recStartedAt = 0;
        var capabilities = { groq_stt_configured: false, edge_tts_available: false, elevenlabs_tts_configured: false };
        var sessionId = getSessionId();
        var currentLang = "en-IN";
        var currentMode = "voice";
        var autoSpeak = true;
        var isListening = false;
        var isBusy = false;
        var isSpeaking = false;
        var recognition = null;
        var wavePhase = 0;
        var speechBoost = 0;
        var activeTranscript = "";
        var lastSttConfidence = 1.0;
        var sentForCurrentMic = false;
        var micSessionError = null;
        var silenceSendTimer = null;
        var isSpeechPaused = false;
        var lastSubmittedText = "";
        var lastSubmittedAt = 0;
        var speechQueueToken = 0;
        var pendingNavTimer = null;

        fetch("/api/voice-agent/capabilities")
            .then(function (r) { return r.json(); })
            .then(function (c) {
                if (c && c.success) {
                    capabilities = c;
                    if (enginePill && c.elevenlabs_tts_configured) {
                        enginePill.classList.remove("d-none");
                    }
                }
            })
            .catch(function () {});

        if (enginePill) {
            enginePill.addEventListener("click", function () {
                speakText("Hello! TripTics AI voice is powered by ElevenLabs multilingual neural speech.", toBcp47Lang(currentLang));
            });
        }

        if (document.getElementById("floating-ai-widget")) {
            triggerBtn.classList.add("vt2-stacked");
            panel.classList.add("vt2-stacked");
        }

        function setStatus(mode, text) {
            statusDot.className = "vt2-status-dot";
            if (mode) statusDot.classList.add("is-" + mode);
            statusText.textContent = text;
            if (statePill) {
                statePill.className = "vt2-state-pill";
                if (mode) statePill.classList.add("is-" + mode);
                var pillMap = { listening: "LISTENING", thinking: "THINKING", executing: "EXECUTING", speaking: "SPEAKING", error: "ERROR" };
                statePill.textContent = pillMap[mode] || "IDLE";
            }
            if (voiceOrb) {
                voiceOrb.className = "vt2-orb-3d";
                if (mode) voiceOrb.classList.add("is-" + mode);
            }
            if (liveTranscriptEl && text && mode === "listening") {
                liveTranscriptEl.textContent = text;
            } else if (liveTranscriptEl && !mode && activeTranscript) {
                liveTranscriptEl.textContent = "Last heard: \"" + activeTranscript.slice(0, 48) + "\"";
            }
        }

        function renderModeUI() {
            voiceStage.classList.toggle("is-text-mode", currentMode === "text");
            modeBtns.forEach(function (b) {
                b.classList.toggle("is-selected", b.getAttribute("data-mode") === currentMode);
            });
            autoSpeak = currentMode === "voice" && autoSpeakBtn.classList.contains("is-active");
        }

        var activePlanCache = null;

        function renderLanguageUI() {
            var cfg = LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"];
            textInput.placeholder = cfg.placeholder;
            langPills.forEach(function (pill) {
                pill.classList.toggle("is-selected", pill.getAttribute("data-lang") === currentLang);
            });
            promptsBox.innerHTML = "";
            var promptList = cfg.prompts;
            if (currentLang === "en-IN" && activePlanCache && activePlanCache.destination && activePlanCache.destination.toLowerCase() !== "all") {
                var d = activePlanCache.destination;
                promptList = [
                    "Select the best feasible stay in " + d,
                    "Best dining options in " + d,
                    "Book a cab in " + d,
                    "Extend trip by 1 day",
                    "Reduce budget by ₹5,000"
                ];
            }
            promptList.forEach(function (promptText) {
                var btn = document.createElement("button");
                btn.type = "button";
                btn.className = "vt2-prompt-chip";
                btn.textContent = promptText;
                btn.addEventListener("click", function () {
                    submitTurn(promptText);
                });
                promptsBox.appendChild(btn);
            });
            if (!isListening && !isBusy && !isSpeaking) {
                setStatus("", "Ready · " + cfg.label);
            }
        }

        function renderActivePlan(plan, rideState) {
            activePlanCache = plan || null;
            var hasRide = Boolean(rideState && (rideState.pickup_location || rideState.destination) && rideState.passenger_count);
            if ((!plan || (!plan.destination && !plan.budget)) && !hasRide) {
                planBar.classList.add("d-none");
                planMeta.innerHTML = "";
                renderLanguageUI();
                return;
            }
            var parts = [];
            if (hasRide) {
                parts.push("<span class='vt2-plan-tag'>Ride: " + escapeHtml(rideState.pickup_location || "Pickup") + " → " + escapeHtml(rideState.destination || "Drop") + "</span>");
                parts.push("<span class='vt2-plan-tag'>" + escapeHtml(rideState.passenger_count) + " Pax</span>");
            } else {
                if (plan.starting_city) {
                    parts.push("<span class='vt2-plan-tag'>" + escapeHtml(plan.starting_city) + " → " + escapeHtml(plan.destination || "Trip") + "</span>");
                } else if (plan.destination && plan.destination !== "all") {
                    parts.push("<span class='vt2-plan-tag'>" + escapeHtml(plan.destination) + "</span>");
                }
                if (plan.days) {
                    parts.push("<span class='vt2-plan-tag'>" + escapeHtml(plan.days) + " Days</span>");
                }
                if (plan.travelers) {
                    parts.push("<span class='vt2-plan-tag'>" + escapeHtml(plan.travelers) + " Travelers</span>");
                }
                if (plan.budget) {
                    parts.push("<span class='vt2-plan-tag'>₹" + Number(plan.budget).toLocaleString("en-IN") + "</span>");
                }
            }
            planMeta.innerHTML = parts.join("");
            planBar.classList.remove("d-none");
            renderLanguageUI();
        }

        function buildCardsElement(cards) {
            if (!cards || !cards.length) return null;
            var wrap = document.createElement("div");
            wrap.className = "vt2-cards-wrap";

            cards.forEach(function (card) {
                var el = document.createElement("div");
                el.className = "vt2-card";

                var head = document.createElement("div");
                head.className = "vt2-card-head";
                var title = document.createElement("div");
                title.className = "vt2-card-title";
                title.textContent = card.title || "";
                head.appendChild(title);
                el.appendChild(head);

                if (card.subtitle) {
                    var sub = document.createElement("div");
                    sub.className = "vt2-card-sub";
                    sub.textContent = card.subtitle;
                    el.appendChild(sub);
                }

                if (card.type === "itinerary" && card.days) {
                    card.days.forEach(function (d) {
                        var row = document.createElement("div");
                        row.className = "vt2-card-row";
                        row.innerHTML = "<div><strong>Day " + escapeHtml(d.day_number) + ":</strong> " +
                            escapeHtml((d.highlights || []).join(" · ")) + "</div>";
                        el.appendChild(row);
                    });
                    if (card.apply_params) {
                        var applyBtn = document.createElement("button");
                        applyBtn.type = "button";
                        applyBtn.className = "vt2-card-btn mt-2";
                        applyBtn.innerHTML = "<i class='bi bi-arrow-repeat'></i> Update Page to " + escapeHtml(card.apply_params.days) + " Days";
                        applyBtn.addEventListener("click", function () {
                            submitPlannerForm(card.apply_params);
                        });
                        el.appendChild(applyBtn);
                    }
                } else if (card.type === "stays" && card.items) {
                    card.items.forEach(function (st) {
                        var row = document.createElement("div");
                        row.className = "vt2-card-row";
                        var info = document.createElement("div");
                        info.innerHTML = "<strong>" + escapeHtml(st.name) + "</strong><div class='text-muted' style='font-size:0.71rem'>★ " +
                            escapeHtml(st.rating || "Verified") + (st.address ? " · " + escapeHtml(st.address) : "") + "</div>";
                        var link = document.createElement("a");
                        link.className = "vt2-card-btn";
                        link.href = st.book_url || card.more_url || "#";
                        if (st.external) {
                            link.target = "_blank";
                            link.rel = "noopener noreferrer";
                        }
                        link.textContent = "Select";
                        row.appendChild(info);
                        row.appendChild(link);
                        el.appendChild(row);
                    });
                    var stayActions = document.createElement("div");
                    stayActions.className = "vt2-card-actions mt-2";
                    if (card.google_hotels_url) {
                        var gLink = document.createElement("a");
                        gLink.className = "vt2-card-btn";
                        gLink.href = card.google_hotels_url;
                        gLink.target = "_blank";
                        gLink.rel = "noopener noreferrer";
                        gLink.innerHTML = "<i class='bi bi-google'></i> Live Prices on Google";
                        stayActions.appendChild(gLink);
                    }
                    if (card.more_url) {
                        var moreLink = document.createElement("a");
                        moreLink.className = "vt2-card-btn is-outline";
                        moreLink.href = card.more_url;
                        moreLink.textContent = "Browse All Stays";
                        stayActions.appendChild(moreLink);
                    }
                    if (stayActions.childNodes.length) {
                        el.appendChild(stayActions);
                    }
                } else if (card.type === "dining" && card.items) {
                    card.items.forEach(function (dn) {
                        var row = document.createElement("div");
                        row.className = "vt2-card-row";
                        row.innerHTML = "<div><strong>" + escapeHtml(dn.name) + "</strong><div class='text-muted' style='font-size:0.71rem'>" +
                            escapeHtml(dn.meta || "") + "</div></div>";
                        el.appendChild(row);
                    });
                } else if (card.type === "rides" && card.items) {
                    card.items.forEach(function (rd) {
                        var row = document.createElement("div");
                        row.className = "vt2-card-row" + (rd.is_lowest ? " is-lowest" : "");
                        var info = document.createElement("div");
                        var badgeHtml = rd.is_lowest
                            ? " <span class='vt2-lowest-badge'>" + escapeHtml(rd.badge || "Most Feasible Tier") + "</span>"
                            : "";
                        info.innerHTML = "<strong>" + escapeHtml(rd.provider) + " " + escapeHtml(rd.vehicle) + "</strong>" + badgeHtml +
                            "<div class='text-muted' style='font-size:0.71rem'>" +
                            escapeHtml(rd.price) + " · " + escapeHtml(rd.eta) + "</div>";
                        var link = document.createElement("a");
                        link.className = "vt2-card-btn";
                        link.href = rd.book_url || card.maps_url || "#";
                        link.target = "_blank";
                        link.rel = "noopener noreferrer";
                        link.textContent = rd.is_lowest ? "Live Fare ↗" : "Book / Price ↗";
                        row.appendChild(info);
                        row.appendChild(link);
                        el.appendChild(row);
                    });
                    var launchTabs = (card.launch_tabs && card.launch_tabs.length) ? card.launch_tabs : [];
                    if (!launchTabs.length && card.items) {
                        var seenProv = {};
                        card.items.forEach(function (rd) {
                            var pn = String(rd.provider || "").trim();
                            if (pn && rd.book_url && !seenProv[pn.toLowerCase()] && launchTabs.length < 3) {
                                seenProv[pn.toLowerCase()] = true;
                                launchTabs.push({ provider: pn, url: rd.book_url });
                            }
                        });
                    }
                    if (launchTabs.length) {
                        var provRow = document.createElement("div");
                        provRow.className = "vt2-card-actions mt-2";
                        launchTabs.forEach(function (tb) {
                            var pBtn = document.createElement("a");
                            pBtn.className = "vt2-card-btn is-outline";
                            pBtn.href = tb.url;
                            pBtn.target = "_blank";
                            pBtn.rel = "noopener noreferrer";
                            pBtn.innerHTML = "<i class='bi bi-taxi-front'></i> " + escapeHtml(tb.provider) + " ↗";
                            provRow.appendChild(pBtn);
                        });
                        el.appendChild(provRow);
                    }
                    var actionsWrap = document.createElement("div");
                    actionsWrap.className = "vt2-card-actions mt-2";
                    if (card.compare_urls && card.compare_urls.length > 1) {
                        var openAllBtn = document.createElement("button");
                        openAllBtn.type = "button";
                        openAllBtn.className = "vt2-card-btn";
                        var provLabel = launchTabs.length ? launchTabs.map(function (t) { return t.provider; }).join(" · ") : "All Cabs";
                        openAllBtn.innerHTML = "<i class='bi bi-box-arrow-up-right'></i> Open All " + card.compare_urls.length + " (" + escapeHtml(provLabel) + ")";
                        openAllBtn.addEventListener("click", function () {
                            var opened = 0;
                            card.compare_urls.forEach(function (u) {
                                if (u) {
                                    var w = window.open(u, "_blank", "noopener,noreferrer");
                                    if (w) opened += 1;
                                }
                            });
                            if (opened < card.compare_urls.length) {
                                setStatus("", "Opened " + opened + "/" + card.compare_urls.length + " tabs — allow pop-ups in address bar once or tap Rapido/Uber/Ola above");
                            }
                        });
                        actionsWrap.appendChild(openAllBtn);
                    }
                    if (card.maps_url) {
                        var mapLink = document.createElement("a");
                        mapLink.className = "vt2-card-btn is-outline";
                        mapLink.href = card.maps_url;
                        mapLink.target = "_blank";
                        mapLink.rel = "noopener noreferrer";
                        mapLink.innerHTML = "<i class='bi bi-map'></i> Route on Maps";
                        actionsWrap.appendChild(mapLink);
                    }
                    if (actionsWrap.childNodes.length) {
                        el.appendChild(actionsWrap);
                    }
                } else if (card.type === "weather") {
                    var wRow = document.createElement("div");
                    wRow.className = "vt2-card-row";
                    wRow.innerHTML = "<div><strong>" + escapeHtml(card.condition) + "</strong> (" + escapeHtml(card.temp) + ")" +
                        (card.backups && card.backups.length ? "<div class='text-muted' style='font-size:0.71rem'>Indoor backups: " + escapeHtml(card.backups.join(", ")) + "</div>" : "") +
                        "</div>";
                    el.appendChild(wRow);
                } else if (card.type === "analytics" && card.metrics) {
                    card.metrics.forEach(function (m) {
                        var mRow = document.createElement("div");
                        mRow.className = "vt2-card-row";
                        mRow.innerHTML = "<span>" + escapeHtml(m.label) + "</span><strong>" + escapeHtml(m.value) + "</strong>";
                        el.appendChild(mRow);
                    });
                    if (card.action_url) {
                        var dLink = document.createElement("a");
                        dLink.className = "vt2-card-btn is-outline mt-2";
                        dLink.href = card.action_url;
                        dLink.textContent = card.action_label || "Open";
                        el.appendChild(dLink);
                    }
                } else if (card.type === "health") {
                    var st = String(card.status || "GREEN").toUpperCase();
                    var stCls = st === "RED" ? "bg-danger text-white" : (st === "ORANGE" ? "bg-warning text-dark" : "bg-success text-white");
                    var hRow = document.createElement("div");
                    hRow.className = "vt2-card-sub mb-2";
                    hRow.innerHTML = "<span class='badge rounded-pill px-2 py-1 " + stCls + "'>" + escapeHtml(st) + " · " + escapeHtml(card.status_label || "") + "</span>" +
                        " <span class='ms-1 fw-semibold'>(" + escapeHtml(card.utilization_pct || 0) + "% utilized)</span>";
                    el.appendChild(hRow);
                    [
                        ["Budget", "₹" + Number(card.budget || 0).toLocaleString("en-IN")],
                        ["Actual Expenses Paid", "₹" + Number(card.actual_expenses || 0).toLocaleString("en-IN")],
                        ["Estimated Remaining", "₹" + Number(card.estimated_remaining || 0).toLocaleString("en-IN")],
                        ["Projected Total", "₹" + Number(card.projected_total || 0).toLocaleString("en-IN")],
                        ["Remaining Headroom", "₹" + Number(card.remaining_budget || 0).toLocaleString("en-IN")]
                    ].forEach(function (pair) {
                        var mRow = document.createElement("div");
                        mRow.className = "vt2-card-row";
                        mRow.innerHTML = "<span>" + escapeHtml(pair[0]) + "</span><strong>" + escapeHtml(pair[1]) + "</strong>";
                        el.appendChild(mRow);
                    });
                    if (card.locked_attractions && card.locked_attractions.length) {
                        var lkEl = document.createElement("div");
                        lkEl.className = "small text-success fw-semibold mt-1";
                        lkEl.textContent = "🔒 Protected: " + card.locked_attractions.join(", ");
                        el.appendChild(lkEl);
                    }
                    if (card.action_url) {
                        var actBtn = document.createElement("a");
                        actBtn.className = "vt2-card-btn mt-2";
                        actBtn.href = card.action_url;
                        actBtn.textContent = card.action_label || "Open";
                        el.appendChild(actBtn);
                    }
                } else if (card.type === "rescue") {
                    [
                        ["Original Projected Cost", "₹" + Number(card.original_cost || 0).toLocaleString("en-IN")],
                        ["Revised Projected Cost", "₹" + Number(card.revised_cost || 0).toLocaleString("en-IN")],
                        ["Estimated Savings", "₹" + Number(card.savings || 0).toLocaleString("en-IN")],
                        [card.feasible ? "Remaining Budget" : "Remaining Deficit", "₹" + Number(card.feasible ? (card.remaining_budget || 0) : (card.remaining_deficit || 0)).toLocaleString("en-IN")]
                    ].forEach(function (pair) {
                        var mRow = document.createElement("div");
                        mRow.className = "vt2-card-row";
                        mRow.innerHTML = "<span>" + escapeHtml(pair[0]) + "</span><strong>" + escapeHtml(pair[1]) + "</strong>";
                        el.appendChild(mRow);
                    });
                    if (card.changes && card.changes.length) {
                        card.changes.forEach(function (chg) {
                            var cRow = document.createElement("div");
                            cRow.className = "vt2-card-row";
                            cRow.innerHTML = "<div><strong>" + escapeHtml(chg.area) + ":</strong> " + escapeHtml(chg.after) +
                                " <span class='text-success fw-semibold'>(-₹" + Number(chg.savings_inr || 0).toLocaleString("en-IN") + ")</span></div>";
                            el.appendChild(cRow);
                        });
                    }
                    if (card.protected_attractions && card.protected_attractions.length) {
                        var pNote = document.createElement("div");
                        pNote.className = "small text-success fw-semibold mt-1";
                        pNote.textContent = "🔒 Protected Must-Visit: " + card.protected_attractions.join(", ");
                        el.appendChild(pNote);
                    }
                    var rRow = document.createElement("div");
                    rRow.className = "d-flex gap-2 mt-2";
                    var applyRBtn = document.createElement("button");
                    applyRBtn.type = "button";
                    applyRBtn.className = "vt2-card-btn";
                    applyRBtn.textContent = card.confirm_text || "Apply Trip Rescue";
                    applyRBtn.addEventListener("click", function () { submitTurn("Yes, confirm apply rescue"); });
                    var keepRBtn = document.createElement("button");
                    keepRBtn.type = "button";
                    keepRBtn.className = "vt2-card-btn is-outline";
                    keepRBtn.textContent = card.cancel_text || "Cancel";
                    keepRBtn.addEventListener("click", function () { submitTurn("Cancel"); });
                    rRow.appendChild(applyRBtn);
                    rRow.appendChild(keepRBtn);
                    el.appendChild(rRow);
                } else if (card.type === "confirmation") {
                    var cSub = document.createElement("div");
                    cSub.className = "vt2-card-sub";
                    cSub.textContent = card.detail || "";
                    el.appendChild(cSub);
                    var actRow = document.createElement("div");
                    actRow.className = "d-flex gap-2 mt-1";
                    var yesBtn = document.createElement("button");
                    yesBtn.type = "button";
                    yesBtn.className = "vt2-card-btn";
                    yesBtn.textContent = card.confirm_text || "Confirm";
                    yesBtn.addEventListener("click", function () { submitTurn("Yes, confirm save"); });
                    var noBtn = document.createElement("button");
                    noBtn.type = "button";
                    noBtn.className = "vt2-card-btn is-outline";
                    noBtn.textContent = card.cancel_text || "Cancel";
                    noBtn.addEventListener("click", function () { submitTurn("Cancel"); });
                    actRow.appendChild(yesBtn);
                    actRow.appendChild(noBtn);
                    el.appendChild(actRow);
                } else if (card.type === "links" && card.links) {
                    card.links.forEach(function (lk) {
                        var lkEl = document.createElement("a");
                        lkEl.className = "vt2-card-btn mt-1";
                        lkEl.href = lk.url;
                        lkEl.textContent = lk.label;
                        el.appendChild(lkEl);
                    });
                }

                wrap.appendChild(el);
            });
            return wrap;
        }

        var AGENT_LABELS = {
            "TravelPlanningAgent": "Route & Itinerary Planner",
            "BudgetGuardianAgent": "Budget Guardian",
            "DestinationDiscoveryAgent": "Destination Finder",
            "AccommodationResearchAgent": "Stay Optimizer",
            "EmergencyReplanningAgent": "Weather & Safety Agent",
            "GroupCoordinationAgent": "Group Split Coordinator",
            "AnalyticsCurrencyAgent": "Analytics & FX Agent",
            "DiningConcierge": "Dining Concierge",
            "RideConcierge": "Cab & Ride Finder",
            "Concierge": "Travel Concierge",
            "TripDiaryVerifier": "Trip Diary Verifier",
            "TripRescue": "Trip Rescue Optimizer",
            "TripHealthMonitor": "Trip Health Monitor",
            "TripPlanner": "Trip Planner",
            "GoogleGemini": "TripTics Gemini AI",
            "NavigationConcierge": "Page Navigator",
            "TravelMemory": "Travel Memory"
        };

        function appendMessage(role, text, meta) {
            var bubble = document.createElement("div");
            bubble.className = "vt2-msg " + (role === "user" ? "vt2-msg-user" : "vt2-msg-assistant");
            if (role === "user") {
                bubble.textContent = text;
            } else {
                bubble.innerHTML = formatRichText(text);
                var cardsEl = buildCardsElement(meta && meta.cards);
                if (cardsEl) {
                    bubble.appendChild(cardsEl);
                }

                var hasSpeech = Boolean(meta && meta.speech_text);
                if (hasSpeech) {
                    var footer = document.createElement("div");
                    footer.className = "vt2-msg-footer";

                    var actionsLeft = document.createElement("div");
                    actionsLeft.className = "vt2-footer-actions";
                    var tools = (meta && meta.executed_tools) || [];
                    if (tools.length) {
                        tools.forEach(function (tname) {
                            var tp = document.createElement("span");
                            tp.className = "vt2-tool-pill";
                            tp.innerHTML = "<i class='bi bi-check2'></i> " + escapeHtml(tname);
                            actionsLeft.appendChild(tp);
                        });
                    } else {
                        var hint = document.createElement("span");
                        hint.textContent = capabilities.elevenlabs_tts_configured
                            ? "ElevenLabs · Groq · Gemini"
                            : "Groq Voice · Google Gemini";
                        actionsLeft.appendChild(hint);
                    }
                    footer.appendChild(actionsLeft);

                    var replayBtn = document.createElement("button");
                    replayBtn.type = "button";
                    replayBtn.className = "vt2-speak-mini";
                    replayBtn.innerHTML = "<i class='bi bi-volume-up'></i> Listen";
                    replayBtn.addEventListener("click", function () {
                        speakText(meta.speech_text, toBcp47Lang(meta.lang || currentLang));
                    });
                    footer.appendChild(replayBtn);
                    bubble.appendChild(footer);
                }
            }
            messagesBox.appendChild(bubble);
            messagesBox.scrollTop = messagesBox.scrollHeight;
        }

        function stopSpeaking() {
            speechQueueToken += 1;
            isSpeechPaused = false;
            if (currentAudioEl) {
                try {
                    currentAudioEl.pause();
                    currentAudioEl.src = "";
                } catch (e) {}
                currentAudioEl = null;
            }
            if (currentAudioUrl) {
                try { URL.revokeObjectURL(currentAudioUrl); } catch (e) {}
                currentAudioUrl = null;
            }
            if (window.speechSynthesis) {
                window.speechSynthesis.cancel();
            }
            isSpeaking = false;
            triggerBtn.classList.remove("is-speaking");
            if (pauseSpeechBtn) {
                pauseSpeechBtn.classList.add("d-none");
                pauseSpeechBtn.innerHTML = "<i class='bi bi-pause-fill'></i> Pause";
            }
            stopSpeechBtn.classList.add("d-none");
            if (!isListening && !isBusy) {
                setStatus("", "Ready · " + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label);
            }
        }

        function togglePauseSpeaking() {
            if (!isSpeaking) return;
            if (currentAudioEl) {
                if (isSpeechPaused) {
                    isSpeechPaused = false;
                    currentAudioEl.play().catch(function () {});
                    if (pauseSpeechBtn) pauseSpeechBtn.innerHTML = "<i class='bi bi-pause-fill'></i> Pause";
                    setStatus("speaking", "Speaking response...");
                } else {
                    isSpeechPaused = true;
                    currentAudioEl.pause();
                    if (pauseSpeechBtn) pauseSpeechBtn.innerHTML = "<i class='bi bi-play-fill'></i> Resume";
                    setStatus("", "Voice paused — tap Resume or Interrupt");
                }
                return;
            }
            if (window.speechSynthesis) {
                if (isSpeechPaused) {
                    isSpeechPaused = false;
                    window.speechSynthesis.resume();
                    if (pauseSpeechBtn) pauseSpeechBtn.innerHTML = "<i class='bi bi-pause-fill'></i> Pause";
                    setStatus("speaking", "Speaking response...");
                } else {
                    isSpeechPaused = true;
                    window.speechSynthesis.pause();
                    if (pauseSpeechBtn) pauseSpeechBtn.innerHTML = "<i class='bi bi-play-fill'></i> Resume";
                    setStatus("", "Voice paused — tap Resume or Interrupt");
                }
            }
        }

        function speakWithBrowserSynthesis(text, targetLang, myToken) {
            if (!text || !window.speechSynthesis) return;
            var chosenVoice = pickBestVoice(targetLang);

            // Split into crisp sentences so TTS sounds natural & yields quickly on barge-in
            var chunks = String(text)
                .split(/(?<=[.!?।])\s+/)
                .map(function (c) { return c.trim(); })
                .filter(Boolean);
            if (!chunks.length) chunks = [text];

            var idx = 0;
            function nextChunk() {
                if (myToken !== speechQueueToken || idx >= chunks.length) {
                    if (myToken === speechQueueToken) {
                        isSpeaking = false;
                        triggerBtn.classList.remove("is-speaking");
                        stopSpeechBtn.classList.add("d-none");
                        if (!isListening && !isBusy) {
                            setStatus("", "Ready · " + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label);
                        }
                    }
                    return;
                }
                var utter = new SpeechSynthesisUtterance(chunks[idx++]);
                utter.lang = targetLang;
                utter.rate = 0.98;
                utter.pitch = 1.0;
                if (chosenVoice) utter.voice = chosenVoice;

                utter.onstart = function () {
                    if (myToken !== speechQueueToken) return;
                    isSpeaking = true;
                    triggerBtn.classList.add("is-speaking");
                    stopSpeechBtn.classList.remove("d-none");
                    setStatus("speaking", "Speaking response (tap mic to interrupt)...");
                };
                utter.onend = function () {
                    nextChunk();
                };
                utter.onerror = function () {
                    if (myToken === speechQueueToken) stopSpeaking();
                };
                window.speechSynthesis.speak(utter);
            }
            nextChunk();
        }

        function speakText(text, lang) {
            if (!text) return;
            stopSpeaking();
            var myToken = speechQueueToken;
            var targetLang = toBcp47Lang(lang || currentLang);

            var activeTtsProvider = "edge-tts";
            if (capabilities.elevenlabs_tts_configured || capabilities.edge_tts_available) {
                fetch("/api/voice-agent/tts", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ text: text, language: targetLang })
                })
                .then(function (resp) {
                    if (myToken !== speechQueueToken) return null;
                    var ct = (resp.headers.get("Content-Type") || "").toLowerCase();
                    activeTtsProvider = (resp.headers.get("X-TTS-Provider") || "edge-tts").toLowerCase();
                    if (resp.ok && ct.indexOf("audio/") !== -1) {
                        return resp.blob();
                    }
                    return null;
                })
                .then(function (blob) {
                    if (myToken !== speechQueueToken) return;
                    if (!blob) {
                        speakWithBrowserSynthesis(text, targetLang, myToken);
                        return;
                    }
                    currentAudioUrl = URL.createObjectURL(blob);
                    currentAudioEl = new Audio(currentAudioUrl);
                    isSpeaking = true;
                    isSpeechPaused = false;
                    triggerBtn.classList.add("is-speaking");
                    if (pauseSpeechBtn) {
                        pauseSpeechBtn.classList.remove("d-none");
                        pauseSpeechBtn.innerHTML = "<i class='bi bi-pause-fill'></i> Pause";
                    }
                    stopSpeechBtn.classList.remove("d-none");
                    setStatus("speaking", activeTtsProvider === "elevenlabs" ? "Speaking via ElevenLabs Voice..." : "Speaking via Edge Neural TTS...");
                    currentAudioEl.onended = function () {
                        if (myToken === speechQueueToken) stopSpeaking();
                    };
                    currentAudioEl.onerror = function () {
                        if (myToken === speechQueueToken) {
                            speakWithBrowserSynthesis(text, targetLang, myToken);
                        }
                    };
                    currentAudioEl.play().catch(function () {
                        if (myToken === speechQueueToken) {
                            speakWithBrowserSynthesis(text, targetLang, myToken);
                        }
                    });
                })
                .catch(function () {
                    if (myToken === speechQueueToken) {
                        speakWithBrowserSynthesis(text, targetLang, myToken);
                    }
                });
                return;
            }
            speakWithBrowserSynthesis(text, targetLang, myToken);
        }

        function drawWaveform() {
            var ctx = waveCanvas.getContext("2d");
            var w = waveCanvas.width;
            var h = waveCanvas.height;
            ctx.clearRect(0, 0, w, h);

            var barCount = 12;
            var gap = w / barCount;
            speechBoost = Math.max(0, speechBoost * 0.92);
            wavePhase += isListening ? (0.18 + speechBoost * 0.14) : (isBusy || isSpeaking ? 0.13 : 0.04);

            if (isListening && micAnalyser && micDataArr) {
                micAnalyser.getByteFrequencyData(micDataArr);
            }

            for (var i = 0; i < barCount; i++) {
                var norm = 0.25;
                if (isListening && micAnalyser && micDataArr) {
                    var binIdx = Math.min(micDataArr.length - 1, Math.floor(i * (micDataArr.length / barCount)));
                    var level = micDataArr[binIdx] / 255.0;
                    norm = 0.22 + level * 0.78;
                } else if (isListening) {
                    var amp = 0.35 + speechBoost * 0.45;
                    norm = 0.25 + amp * Math.abs(Math.sin(wavePhase + i * 0.55));
                } else if (isBusy || isSpeaking) {
                    norm = 0.28 + 0.55 * Math.abs(Math.sin(wavePhase + i * 0.5));
                } else {
                    norm = 0.25 + 0.08 * Math.sin(wavePhase + i * 0.45);
                }

                var barH = Math.max(4, Math.min(h - 2, norm * (h - 2)));
                var x = i * gap + gap * 0.32;
                var y = (h - barH) / 2;

                if (isListening) {
                    ctx.fillStyle = "#34D399";
                } else if (isBusy) {
                    ctx.fillStyle = "#818CF8";
                } else if (isSpeaking) {
                    ctx.fillStyle = "#38BDF8";
                } else {
                    ctx.fillStyle = "rgba(129, 140, 248, 0.55)";
                }

                ctx.beginPath();
                if (ctx.roundRect) {
                    ctx.roundRect(x, y, Math.max(4, gap * 0.36), barH, 3);
                } else {
                    ctx.rect(x, y, Math.max(4, gap * 0.36), barH);
                }
                ctx.fill();
            }
            window.requestAnimationFrame(drawWaveform);
        }

        function resetMicUi() {
            if (silenceSendTimer) {
                clearTimeout(silenceSendTimer);
                silenceSendTimer = null;
            }
            if (recTimerHandle) {
                clearInterval(recTimerHandle);
                recTimerHandle = null;
            }
            micAnalyser = null;
            micDataArr = null;
            if (micAudioCtx) {
                try { micAudioCtx.close(); } catch (e) {}
                micAudioCtx = null;
            }
            if (stopRecBtn) stopRecBtn.classList.add("d-none");
            isListening = false;
            speechBoost = 0;
            micBtn.classList.remove("is-listening");
            triggerBtn.classList.remove("is-listening");
            micIcon.className = "bi bi-mic-fill";
        }

        function finishListening(shouldSend) {
            var textToSend = (textInput.value || activeTranscript || "").trim();
            var recRef = recognition;
            recognition = null;
            resetMicUi();

            if (shouldSend && textToSend && !sentForCurrentMic) {
                sentForCurrentMic = true;
                if (recRef) { try { recRef.stop(); } catch (e) {} }
                submitTurn(textToSend);
                return;
            }
            if (recRef) { try { recRef.stop(); } catch (e) {} }
            if (!isBusy && !isSpeaking) {
                setStatus("", shouldSend && !textToSend
                    ? "Did not catch speech — tap Mic or type below"
                    : "Ready · " + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label);
            }
        }

        function startListening() {
            if (pendingNavTimer) {
                clearTimeout(pendingNavTimer);
                pendingNavTimer = null;
            }
            if (isListening) {
                finishListening(true);
                return;
            }
            // Barge-in: immediately interrupt active concierge speech when user taps mic
            stopSpeaking();

            if (currentMode === "text") {
                currentMode = "voice";
                renderModeUI();
            }

            // Groq Whisper Audio Upload Recorder when configured (with Web Speech fallback)
            if (capabilities.groq_stt_configured && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder) {
                startGroqRecorder();
                return;
            }

            startBrowserSpeechRec();

            function startGroqRecorder() {
                navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
                    var recChunks = [];
                    var candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
                    var chosenMime = "";
                    if (typeof MediaRecorder.isTypeSupported === "function") {
                        for (var c = 0; c < candidates.length; c++) {
                            if (MediaRecorder.isTypeSupported(candidates[c])) { chosenMime = candidates[c]; break; }
                        }
                    }
                    var recorder = chosenMime ? new MediaRecorder(stream, { mimeType: chosenMime }) : new MediaRecorder(stream);
                    var actualMime = (recorder.mimeType || chosenMime || "audio/webm").toLowerCase();
                    var uploadExt = actualMime.indexOf("mp4") !== -1 ? "m4a" : (actualMime.indexOf("ogg") !== -1 ? "ogg" : "webm");
                    var stopped = false;
                    var speechDetected = false;
                    var peakLevel = 0;
                    var lastSpeechAt = Date.now();

                    // Connect real-time microphone audio analyser for live waveform + endpoint VAD
                    try {
                        var AudioCtx = window.AudioContext || window.webkitAudioContext;
                        if (AudioCtx) {
                            micAudioCtx = new AudioCtx();
                            var srcNode = micAudioCtx.createMediaStreamSource(stream);
                            micAnalyser = micAudioCtx.createAnalyser();
                            micAnalyser.fftSize = 64;
                            micDataArr = new Uint8Array(micAnalyser.frequencyBinCount);
                            srcNode.connect(micAnalyser);
                        }
                    } catch (e) {}

                    isListening = true;
                    micBtn.classList.add("is-listening");
                    triggerBtn.classList.add("is-listening");
                    micIcon.className = "bi bi-stop-fill";
                    recStartedAt = Date.now();
                    function updateRecTimer() {
                        var nowMs = Date.now();
                        var elapsedMs = nowMs - recStartedAt;
                        var sec = Math.max(0, Math.floor(elapsedMs / 1000));
                        var mm = String(Math.floor(sec / 60)).padStart(2, "0");
                        var ss = String(sec % 60).padStart(2, "0");
                        if (recTimerEl) recTimerEl.textContent = "REC " + mm + ":" + ss;

                        // Sample real microphone volume for VAD endpointing
                        if (micAnalyser && micDataArr) {
                            var sumSq = 0;
                            for (var k = 0; k < micDataArr.length; k++) {
                                var v = micDataArr[k] / 255.0;
                                sumSq += v * v;
                            }
                            var rms = Math.sqrt(sumSq / Math.max(1, micDataArr.length));
                            if (rms > peakLevel) peakLevel = rms;
                            if (rms > 0.045) {
                                speechDetected = true;
                                lastSpeechAt = nowMs;
                                if (liveTranscriptEl) liveTranscriptEl.textContent = "Voice detected (" + mm + ":" + ss + ") — keep speaking, pauses auto-send cleanly";
                            }
                        } else if (elapsedMs > 800) {
                            // If AudioContext unavailable, allow clean manual stop / 12s timer
                            speechDetected = true;
                        }

                        // Auto-endpoint ONLY after genuine speech followed by 2.0s trailing silence (never cut off mid-sentence!)
                        if (speechDetected && elapsedMs >= 2000 && (nowMs - lastSpeechAt) >= 2000) {
                            stopNow();
                        } else if (!speechDetected && elapsedMs >= 8500) {
                            stopNow();
                        }
                    }
                    updateRecTimer();
                    recTimerHandle = setInterval(updateRecTimer, 200);
                    if (stopRecBtn) stopRecBtn.classList.remove("d-none");
                    setStatus("listening", "MIC RECORDING (" + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label + ") — Speak full sentence, then pause or tap Stop");

                    recorder.ondataavailable = function (ev) {
                        if (ev.data && ev.data.size > 0) recChunks.push(ev.data);
                    };
                    recorder.onstop = function () {
                        if (silenceSendTimer) { clearTimeout(silenceSendTimer); silenceSendTimer = null; }
                        stream.getTracks().forEach(function (t) { try { t.stop(); } catch (e) {} });
                        resetMicUi();
                        var blob = new Blob(recChunks, { type: actualMime || "audio/webm" });
                        if (blob.size < 256 || (micAnalyser && !speechDetected && peakLevel < 0.035 && blob.size < 3500)) {
                            setStatus("", "No speech detected — hold mic closer or type below");
                            if (liveTranscriptEl) liveTranscriptEl.textContent = "No clear voice heard — tap Mic again or type below";
                            return;
                        }
                        setStatus("thinking", "Transcribing your speech via Groq Whisper...");
                        var fd = new FormData();
                        fd.append("audio", blob, "voice." + uploadExt);
                        fd.append("language", toBcp47Lang(currentLang));
                        fetch("/api/voice-agent/stt", { method: "POST", body: fd })
                            .then(function (r) { return r.json(); })
                            .then(function (d) {
                                if (d && d.success && d.transcript) {
                                    activeTranscript = d.transcript;
                                    var recLang = d.detected_language || currentLang;
                                    if (LANG_CONFIG[recLang]) currentLang = recLang;
                                    var langTag = (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label;
                                    if (liveTranscriptEl) liveTranscriptEl.textContent = "Heard (" + langTag + "): \"" + d.transcript + "\"";
                                    setStatus("executing", "Heard: \"" + d.transcript + "\" — reasoning with Google Gemini...");
                                    submitTurn(d.transcript, d.confidence || 0.94);
                                } else if (d && d.fallback === "browser_speech" && (window.SpeechRecognition || window.webkitSpeechRecognition)) {
                                    setStatus("listening", "Using browser voice fallback — speak now or type below");
                                    startBrowserSpeechRec();
                                } else {
                                    setStatus("error", (d && d.error) || "Could not hear clear speech — type below");
                                }
                            })
                            .catch(function () {
                                if (window.SpeechRecognition || window.webkitSpeechRecognition) {
                                    setStatus("listening", "Using browser voice fallback — speak now");
                                    startBrowserSpeechRec();
                                } else {
                                    setStatus("error", "Groq Whisper unreachable — please type below");
                                }
                            });
                    };

                    var stopNow = function (ev) {
                        if (ev) ev.stopImmediatePropagation();
                        if (stopped) return;
                        stopped = true;
                        micBtn.removeEventListener("click", stopNow, true);
                        if (stopRecBtn) stopRecBtn.removeEventListener("click", stopNow, false);
                        if (silenceSendTimer) { clearTimeout(silenceSendTimer); silenceSendTimer = null; }
                        try {
                            if (recorder.state !== "inactive") recorder.stop();
                        } catch (e) {}
                    };
                    micBtn.addEventListener("click", stopNow, true);
                    if (stopRecBtn) stopRecBtn.addEventListener("click", stopNow, false);
                    recorder.start(250);
                    silenceSendTimer = setTimeout(function () {
                        if (recorder.state === "recording") stopNow();
                    }, 25000);
                }).catch(function () {
                    setStatus("error", "Microphone permission denied — allow mic or type below");
                });
            }

            function startBrowserSpeechRec() {
            var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
            if (!SpeechRec) {
                setStatus("error", "Voice mic unavailable — please type below");
                textInput.focus();
                return;
            }

            activeTranscript = "";
            lastSttConfidence = 1.0;
            sentForCurrentMic = false;
            micSessionError = null;

            recognition = new SpeechRec();
            recognition.lang = toBcp47Lang(currentLang);
            recognition.continuous = true;
            recognition.interimResults = true;
            recognition.maxAlternatives = 3;

            isListening = true;
            micBtn.classList.add("is-listening");
            triggerBtn.classList.add("is-listening");
            micIcon.className = "bi bi-stop-fill";
            setStatus("listening", "Listening (" + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label + ") — speak now");

            recognition.onsoundstart = function () { speechBoost = 0.85; };
            recognition.onspeechstart = function () { speechBoost = 1.0; };

            function chooseBestSpeechAlt(resItem) {
                if (!resItem || !resItem.length) return { text: "", conf: 1.0 };
                var bestAlt = resItem[0];
                var bestScore = -1;
                var domainRe = /\b(?:four|three|two|five|iskcon|planetarium|bangalore|bengaluru|visakhapatnam|hyderabad|amritsar|palace|temple|cab|cabs|services|service|local|tabs|ride|rapido|uber|ola|days|budget)\b/i;
                for (var a = 0; a < resItem.length; a++) {
                    var cand = resItem[a];
                    var txt = (cand && cand.transcript) ? cand.transcript.trim() : "";
                    var conf = (typeof cand.confidence === "number" && cand.confidence > 0) ? cand.confidence : 0.85;
                    var sc = conf + (domainRe.test(txt) ? 0.12 : 0) - (a * 0.03);
                    if (sc > bestScore) {
                        bestScore = sc;
                        bestAlt = cand;
                    }
                }
                var finalConf = (bestAlt && typeof bestAlt.confidence === "number" && bestAlt.confidence > 0) ? bestAlt.confidence : 1.0;
                return { text: (bestAlt && bestAlt.transcript) ? bestAlt.transcript.trim() : "", conf: finalConf };
            }

            recognition.onresult = function (event) {
                var parts = [];
                var confSum = 0;
                var confCnt = 0;
                for (var i = 0; i < event.results.length; i++) {
                    var picked = chooseBestSpeechAlt(event.results[i]);
                    if (picked.text) {
                        parts.push(picked.text);
                        if (event.results[i].isFinal) {
                            confSum += picked.conf;
                            confCnt += 1;
                        }
                    }
                }
                activeTranscript = parts.join(" ").trim();
                lastSttConfidence = confCnt > 0 ? Math.max(0.1, Math.min(1.0, confSum / confCnt)) : 1.0;
                textInput.value = activeTranscript;
                speechBoost = 1.0;

                if (silenceSendTimer) clearTimeout(silenceSendTimer);
                if (activeTranscript) {
                    setStatus("listening", "Heard: \"" + activeTranscript.slice(0, 32) + (activeTranscript.length > 32 ? "..." : "") + "\" · tap Stop to send");
                    silenceSendTimer = setTimeout(function () {
                        if (isListening && activeTranscript) {
                            finishListening(true);
                        }
                    }, 3200);
                }
            };

            recognition.onerror = function (event) {
                var errCode = (event && event.error) ? event.error : "unknown";
                if (errCode === "aborted" && sentForCurrentMic) return;
                micSessionError = errCode;
                var recRef = recognition;
                recognition = null;
                resetMicUi();
                if (recRef) { try { recRef.abort(); } catch (e) {} }

                var msgMap = {
                    "not-allowed": "Mic permission blocked — allow microphone in browser address bar",
                    "service-not-allowed": "Speech service blocked — allow mic or switch to Text mode",
                    "audio-capture": "No working mic detected — check Windows sound input",
                    "network": "Browser speech service unreachable — type your request below",
                    "no-speech": "No speech heard — tap Mic and speak clearly"
                };
                setStatus("", msgMap[errCode] || ("Voice error (" + errCode + ") — please type below"));
            };

            recognition.onend = function () {
                if (sentForCurrentMic || micSessionError) {
                    recognition = null;
                    resetMicUi();
                    return;
                }
                finishListening(true);
            };

            try {
                recognition.start();
            } catch (e) {
                recognition = null;
                resetMicUi();
                setStatus("", "Could not start microphone — please type below");
            }
            }
        }

        function handleClientAction(action) {
            if (!action || !action.type) return;
            var delay = Math.max(400, Number(action.delay_ms || 1200));
            if (action.type === "set_theme" && action.theme) {
                var tVal = action.theme === "dark" ? "dark" : "light";
                document.documentElement.setAttribute("data-theme", tVal);
                try { window.localStorage.setItem("triptics_theme", tVal); } catch (e) {}
                var tIcon = document.getElementById("ttThemeIcon");
                var tLbl = document.getElementById("ttThemeLabel");
                if (tIcon) tIcon.className = tVal === "dark" ? "bi bi-sun-fill text-warning" : "bi bi-moon-stars-fill";
                if (tLbl) tLbl.textContent = tVal === "dark" ? "Light" : "Dark";
                setStatus("", tVal === "dark" ? "Dark Mode active" : "Light Mode active");
            } else if (action.type === "navigate_planner" && action.params) {
                pendingNavTimer = setTimeout(function () {
                    submitPlannerForm(action.params);
                }, delay);
            } else if (action.type === "navigate_url" && action.url) {
                try { window.sessionStorage.setItem("vt2_panel_open", "1"); } catch (e) {}
                pendingNavTimer = setTimeout(function () {
                    var targetUrl = String(action.url || "");
                    var hashIdx = targetUrl.indexOf("#");
                    if (hashIdx >= 0) {
                        var targetPath = targetUrl.slice(0, hashIdx) || window.location.pathname;
                        var targetHash = targetUrl.slice(hashIdx);
                        if (targetPath === window.location.pathname && document.querySelector(targetHash)) {
                            document.querySelector(targetHash).scrollIntoView({ behavior: "smooth", block: "center" });
                            return;
                        }
                    }
                    window.location.href = targetUrl;
                }, delay);
            } else if (action.type === "open_url" && action.url) {
                pendingNavTimer = setTimeout(function () {
                    var w = null;
                    try { w = window.open(action.url, "_blank", "noopener,noreferrer"); } catch (e) {}
                    if (!w) {
                        setStatus("", "Popup blocked — tap 'Live Prices on Google' above");
                    } else {
                        setStatus("", action.label || "Opened Google Hotels live prices in new tab");
                    }
                }, delay);
            } else if (action.type === "open_ride") {
                var urls = (action.urls && action.urls.length) ? action.urls : (action.best_url ? [action.best_url] : []);
                if (!urls.length) return;
                var launchRideTabs = function () {
                    var opened = 0;
                    urls.forEach(function (u) {
                        if (!u) return;
                        try {
                            var w = window.open(u, "_blank", "noopener,noreferrer");
                            if (w) opened += 1;
                        } catch (e) {}
                    });
                    if (opened < urls.length) {
                        setStatus("", "Opened " + opened + "/" + urls.length + " tabs (browser blocked extra pop-ups) — allow pop-ups for localhost once, or tap Open All / individual links above");
                    } else {
                        setStatus("", "Opened all " + opened + " local cab services in separate tabs");
                    }
                };
                if (Number(action.delay_ms || 0) === 0) {
                    launchRideTabs();
                } else {
                    pendingNavTimer = setTimeout(launchRideTabs, Math.max(200, Number(action.delay_ms)));
                }
            }
        }

        function submitTurn(messageText, confOverride) {
            var clean = (messageText || "").trim();
            if (!clean || isBusy) return;
            var nowMs = Date.now();
            if (clean === lastSubmittedText && (nowMs - lastSubmittedAt) < 1800) return;
            lastSubmittedText = clean;
            lastSubmittedAt = nowMs;
            var sendConf = (typeof confOverride === "number") ? confOverride : (sentForCurrentMic ? lastSttConfidence : 1.0);
            lastSttConfidence = 1.0;

            stopSpeaking();
            textInput.value = "";
            if (liveTranscriptEl) liveTranscriptEl.textContent = "You: \"" + clean.slice(0, 60) + (clean.length > 60 ? "..." : "") + "\"";
            appendMessage("user", clean);

            if (currentAbortCtrl) {
                try { currentAbortCtrl.abort(); } catch (e) {}
            }
            currentAbortCtrl = (typeof AbortController !== "undefined") ? new AbortController() : null;

            isBusy = true;
            sendBtn.disabled = true;
            setStatus("thinking", "Consulting TripTics concierge...");

            fetch("/api/voice-agent/turn", {
                method: "POST",
                signal: currentAbortCtrl ? currentAbortCtrl.signal : undefined,
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    message: clean,
                    language: currentLang,
                    session_id: sessionId,
                    stt_confidence: sendConf,
                    page_context: extractPageContext()
                })
            })
            .then(function (res) { return res.json(); })
            .then(function (data) {
                isBusy = false;
                sendBtn.disabled = false;

                if (!data || !data.success) {
                    setStatus("error", (data && data.error) || "Could not process request");
                    appendMessage("assistant", (data && data.error) || "I could not process that request. Please try again.", {});
                    return;
                }

                if (data.language && LANG_CONFIG[data.language] && data.language !== currentLang && !(currentLang === "tenglish" && data.language === "en-IN")) {
                    currentLang = data.language;
                }

                if (data.client_action) {
                    setStatus("executing", data.client_action.label || "Executing website action...");
                }

                renderActivePlan(data.active_plan || null, data.ride_state || null);
                renderLanguageUI();
                try {
                    window.dispatchEvent(new CustomEvent("triptics:voice-state-updated", { detail: data }));
                } catch (e) {}
                if (data.saved_plans && data.saved_plans.length) {
                    resumeBtn.classList.remove("d-none");
                }

                appendMessage("assistant", data.reply, {
                    cards: data.cards || [],
                    tasks: data.tasks || [],
                    executed_tools: data.executed_tools || [],
                    speech_text: data.speech_text || "",
                    lang: (currentLang === "tenglish" ? "tenglish" : (data.language || currentLang))
                });

                if (autoSpeak && currentMode === "voice" && data.speech_text) {
                    speakText(data.speech_text, toBcp47Lang(data.language || currentLang));
                } else {
                    setStatus("", "Ready · " + (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).label);
                }

                if (data.client_action) {
                    handleClientAction(data.client_action);
                }
            })
            .catch(function (err) {
                isBusy = false;
                sendBtn.disabled = false;
                if (err && err.name === "AbortError") {
                    setStatus("", "Cancelled");
                    return;
                }
                setStatus("error", "Connection issue — please try again");
                appendMessage("assistant", "I encountered a connection issue reaching TripTics. Please try again.", {});
            });
        }

        function hydrateMemory() {
            fetch("/api/voice-agent/memory?session_id=" + encodeURIComponent(sessionId))
                .then(function (res) { return res.json(); })
                .then(function (mem) {
                    if (!mem || !mem.success) return;
                    if (mem.preferences && mem.preferences.preferred_language && LANG_CONFIG[mem.preferences.preferred_language]) {
                        currentLang = mem.preferences.preferred_language;
                    }
                    renderLanguageUI();
                    renderActivePlan(mem.active_plan || null);

                    if (mem.saved_plans && mem.saved_plans.length) {
                        resumeBtn.classList.remove("d-none");
                    }

                    messagesBox.innerHTML = "";
                    if (mem.history && mem.history.length) {
                        mem.history.forEach(function (item) {
                            appendMessage(item.role, item.text, {
                                cards: item.cards || [],
                                tasks: item.tasks || [],
                                speech_text: (item.text || "").replace(/\*\*/g, ""),
                                lang: item.lang || currentLang
                            });
                        });
                    } else {
                        appendMessage("assistant", (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).welcome, {});
                    }
                })
                .catch(function () {
                    renderLanguageUI();
                    appendMessage("assistant", LANG_CONFIG["en-IN"].welcome, {});
                });
        }

        function togglePanel(open) {
            var next = typeof open === "boolean" ? open : !panel.classList.contains("is-open");
            panel.classList.toggle("is-open", next);
            triggerBtn.setAttribute("aria-expanded", String(next));
            panel.setAttribute("aria-hidden", String(!next));
            try { window.sessionStorage.setItem("vt2_panel_open", next ? "1" : "0"); } catch (e) {}
        }

        triggerBtn.addEventListener("click", function () { togglePanel(); });
        closeBtn.addEventListener("click", function () { togglePanel(false); });
        if (minimizeBtn) {
            minimizeBtn.addEventListener("click", function () { togglePanel(false); });
        }
        if (expandBtn) {
            expandBtn.addEventListener("click", function () {
                var exp = !panel.classList.contains("is-expanded");
                panel.classList.toggle("is-expanded", exp);
                if (expandIcon) {
                    expandIcon.className = exp ? "bi bi-arrows-angle-contract" : "bi bi-arrows-angle-expand";
                }
            });
        }
        if (chatModeBtn) {
            chatModeBtn.addEventListener("click", function () {
                var compact = !voiceStage.classList.contains("is-chat-compact");
                voiceStage.classList.toggle("is-chat-compact", compact);
                chatModeBtn.classList.toggle("is-active", compact);
            });
        }
        if (pauseSpeechBtn) pauseSpeechBtn.addEventListener("click", togglePauseSpeaking);
        stopSpeechBtn.addEventListener("click", stopSpeaking);

        autoSpeakBtn.addEventListener("click", function () {
            var next = !autoSpeakBtn.classList.contains("is-active");
            autoSpeakBtn.classList.toggle("is-active", next);
            autoSpeakBtn.innerHTML = next ? "<i class='bi bi-volume-up-fill'></i>" : "<i class='bi bi-volume-mute-fill'></i>";
            autoSpeak = next && currentMode === "voice";
            if (!autoSpeak) stopSpeaking();
        });

        modeBtns.forEach(function (btn) {
            btn.addEventListener("click", function () {
                currentMode = btn.getAttribute("data-mode") || "voice";
                if (currentMode === "text") {
                    if (isListening) finishListening(false);
                    stopSpeaking();
                    textInput.focus();
                }
                renderModeUI();
            });
        });

        langPills.forEach(function (pill) {
            pill.addEventListener("click", function () {
                if (isListening) finishListening(false);
                currentLang = pill.getAttribute("data-lang") || "en-IN";
                renderLanguageUI();
            });
        });

        resumeBtn.addEventListener("click", function () {
            fetch("/api/voice-agent/continue", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ session_id: sessionId })
            })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (d && d.success && d.active_plan) {
                    renderActivePlan(d.active_plan);
                    var p = d.active_plan;
                    var summary = "Resumed your **" + (p.destination || "Trip") +
                        "** plan (" + (p.days || 3) + " days, " + (p.travelers || 2) + " travelers, ₹" + Number(p.budget || 0).toLocaleString("en-IN") + "). How would you like to refine it?";
                    appendMessage("assistant", summary, { speech_text: summary.replace(/\*\*/g, "") });
                }
            });
        });

        resetBtn.addEventListener("click", function () {
            if (isListening) finishListening(false);
            stopSpeaking();
            fetch("/api/voice-agent/reset", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ session_id: sessionId, keep_preferences: true })
            })
            .then(function () {
                renderActivePlan(null);
                messagesBox.innerHTML = "";
                appendMessage("assistant", (LANG_CONFIG[currentLang] || LANG_CONFIG["en-IN"]).welcome, {});
            });
        });

        micBtn.addEventListener("click", startListening);
        if (voiceOrb) {
            voiceOrb.addEventListener("click", startListening);
        }
        textInput.addEventListener("input", function () {
            if (isSpeaking) stopSpeaking();
        });
        form.addEventListener("submit", function (e) {
            e.preventDefault();
            if (isListening) {
                finishListening(true);
                return;
            }
            var val = (textInput.value || "").trim();
            if (!val) {
                setStatus("", "Type or speak a travel request first");
                textInput.focus();
                return;
            }
            submitTurn(val);
        });

        // Re-open automatically across voice-initiated page navigation
        try {
            if (window.sessionStorage.getItem("vt2_panel_open") === "1") {
                togglePanel(true);
            }
        } catch (e) {}

        renderModeUI();
        renderLanguageUI();
        hydrateMemory();
        window.requestAnimationFrame(drawWaveform);
    });
})();
