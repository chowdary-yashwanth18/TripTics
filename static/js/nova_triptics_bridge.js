/* ============================================================================
 * static/js/nova_triptics_bridge.js
 * Connects TripTics Flask UI & Backend APIs to NOVA (http://127.0.0.1:8000)
 * via window.NOVA.init(...) and window.NOVA.registerAction(...)
 * ============================================================================ */
(function (global) {
    "use strict";

    var NOVA_API_URL = (global.TRIPTICS_NOVA_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
    var TRIPTICS_SID_KEY = "triptics_nova_host_sid";

    function getTripTicsHostSid() {
        try {
            var existing = global.localStorage.getItem(TRIPTICS_SID_KEY);
            if (existing) return existing;
            var created = "tt_nova_" + Math.random().toString(36).slice(2, 10);
            global.localStorage.setItem(TRIPTICS_SID_KEY, created);
            return created;
        } catch (e) {
            return "tt_nova_default";
        }
    }

    var cachedTripContext = {
        active_plan: null,
        diary_summary: null,
    };

    var navTimer = null;
    function scheduleSafeNavigation(urlOrAction, delayMs) {
        if (navTimer) clearTimeout(navTimer);
        var wait = Math.max(2400, Number(delayMs) || 2800);
        navTimer = setTimeout(function () {
            if (typeof urlOrAction === "function") {
                urlOrAction();
            } else if (typeof urlOrAction === "string" && urlOrAction.startsWith("/")) {
                global.location.href = urlOrAction;
            }
        }, wait);
    }

    function submitPlannerPost(params) {
        if (!params) return;
        var form = document.createElement("form");
        form.method = "POST";
        form.action = "/planner";
        form.style.display = "none";
        var fields = {
            starting_city: params.starting_city || "Visakhapatnam",
            target_state: params.target_state || params.destination || "Araku",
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

    async function callTripTicsTool(toolName, args) {
        var sid = getTripTicsHostSid();
        var resp = await fetch("/api/voice-agent/execute-tool", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tool: toolName, args: args || {}, session_id: sid }),
        });
        var data = await resp.json();
        if (data && data.active_plan) {
            cachedTripContext.active_plan = data.active_plan;
        }
        return data;
    }

    async function refreshCachedTripTicsContext() {
        var sid = getTripTicsHostSid();
        try {
            var mResp = await fetch("/api/voice-agent/memory?session_id=" + encodeURIComponent(sid), {
                credentials: "same-origin",
            });
            var mData = await mResp.json();
            if (mData && mData.success && mData.active_plan) {
                cachedTripContext.active_plan = mData.active_plan;
            }
        } catch (e) {}
        try {
            var eData = await callTripTicsTool("show_expense_summary", {});
            if (eData && eData.success) {
                cachedTripContext.diary_summary = eData;
            }
        } catch (e) {}
    }

    function readDomTripValues() {
        var destEl = document.querySelector("#destination, input[name='target_state'], input[name='destination']");
        var startEl = document.querySelector("#starting_city, input[name='starting_city']");
        var budEl = document.querySelector("#budget, input[name='budget']");
        var daysEl = document.querySelector("#days, input[name='days']");
        var travEl = document.querySelector("#travelers, input[name='travelers']");
        return {
            path: global.location.pathname,
            form_starting_city: startEl && startEl.value ? startEl.value.trim() : null,
            form_destination: destEl && destEl.value ? destEl.value.trim() : null,
            form_budget: budEl && budEl.value ? Number(budEl.value) : null,
            form_days: daysEl && daysEl.value ? Number(daysEl.value) : null,
            form_travelers: travEl && travEl.value ? Number(travEl.value) : null,
            active_plan: cachedTripContext.active_plan,
            diary_summary: cachedTripContext.diary_summary,
        };
    }

    function syncDomInputsFromPlan(ap) {
        if (!ap) return;
        var map = [
            ["input[name='starting_city'], #starting_city", ap.starting_city],
            ["input[name='target_state'], input[name='destination'], #destination", ap.destination],
            ["input[name='budget'], #budget", ap.budget],
            ["input[name='days'], #days", ap.days],
            ["input[name='travelers'], #travelers", ap.travelers],
        ];
        map.forEach(function (pair) {
            if (pair[1] === undefined || pair[1] === null) return;
            var el = document.querySelector(pair[0]);
            if (el) el.value = String(pair[1]);
        });
    }

    function syncInteractiveAttractionsOnResults(selectedList) {
        if (!Array.isArray(selectedList) || typeof global.recalculateInteractiveItinerary !== "function") return;
        var boxes = document.querySelectorAll(".itinerary-attr-toggle");
        if (!boxes.length) return;
        var lowSet = selectedList.map(function (s) { return String(s || "").toLowerCase(); });
        boxes.forEach(function (cb) {
            var nm = String(cb.value || "").toLowerCase();
            cb.checked = lowSet.indexOf(nm) !== -1;
        });
        try {
            global.recalculateInteractiveItinerary("Updated via NOVA voice assistant");
        } catch (e) {}
    }

    function initNovaBridge() {
        if (!global.NOVA || typeof global.NOVA.init !== "function") return;

        // Avoid duplicate floating concierge widgets when NOVA is active
        var legacyFab = document.getElementById("vt2-voice-widget");
        if (legacyFab) {
            legacyFab.style.display = "none";
        }

        refreshCachedTripTicsContext();

        global.NOVA.init({
            apiUrl: NOVA_API_URL,
            assistantName: "NOVA",
            language: "auto",
            gender: "female",
            speed: 1.0,
            conversationMode: true,
            wakeWordEnabled: true,
            useBackendDemoTools: false,
            suggestions: [
                "Plan a 3-day trip from Vizag to Araku for 4 friends under ₹20,000",
                "Find affordable hotels in Visakhapatnam",
                "Compare cabs in Hyderabad for 4 people",
                "Add ₹500 for food and check remaining budget",
                "Take me to my trip diary"
            ],
            getContext: readDomTripValues,
        })

        // 1. General TripTics overview (prevents accidental navigation on "tell me about this website")
        .registerAction({
            name: "get_triptics_info",
            category: "information",
            description: "Answer general questions about the TripTics website, features, and capabilities without navigating away.",
            parameters: {
                type: "object",
                properties: {
                    topic: { type: "string", description: "Topic user asked about" }
                }
            },
            handler: async function (args) {
                var res = await callTripTicsTool("website_info", args || {});
                return { ok: Boolean(res.success), verified: Boolean(res.success), overview: res.overview };
            }
        })

        // 2. Inspect active trip & Trip Diary summary
        .registerAction({
            name: "get_current_trip_and_budget",
            category: "memory",
            description: "Get the active planned trip (destination, origin, days, travelers, budget, remaining budget, selected hotel & attractions) and Trip Diary spending.",
            parameters: { type: "object", properties: {} },
            handler: async function () {
                await refreshCachedTripTicsContext();
                var cur = await callTripTicsTool("get_current_trip", {});
                var exp = await callTripTicsTool("show_expense_summary", {});
                return {
                    ok: true,
                    verified: true,
                    active_plan: cur.active_plan || null,
                    trip_diary_summary: exp && exp.success ? exp : null,
                };
            }
        })

        // 3. Search destinations
        .registerAction({
            name: "search_destinations",
            category: "discovery",
            description: "Search grounded TripTics tourist destinations by keyword, style (beach, hill, temple, adventure), budget, days, or travelers.",
            parameters: {
                type: "object",
                properties: {
                    query: { type: "string", description: "Destination keyword, state, or theme (e.g. Goa, beach, hill)" },
                    starting_city: { type: "string" },
                    budget: { type: "integer" },
                    days: { type: "integer" },
                    travelers: { type: "integer" },
                    travel_style: { type: "string" }
                }
            },
            handler: async function (args) {
                var acPromise = args.query
                    ? fetch("/api/locations/autocomplete?q=" + encodeURIComponent(args.query) + "&limit=6").then(function (r) { return r.json(); }).catch(function () { return null; })
                    : Promise.resolve(null);
                var toolRes = await callTripTicsTool("search_destinations", args || {});
                var acData = await acPromise;
                if (document.querySelector("#destination")) {
                    global.NOVA.highlight("#destination");
                }
                return {
                    ok: Boolean(toolRes.success),
                    verified: Boolean(toolRes.success),
                    summary: toolRes.summary || "",
                    matches: (toolRes.data && toolRes.data.matches ? toolRes.data.matches.slice(0, 4) : []),
                    autocomplete_suggestions: (acData && acData.results ? acData.results.slice(0, 5) : []),
                };
            }
        })

        // 4. Create full trip itinerary & open results page
        .registerAction({
            name: "create_trip_plan",
            category: "planning",
            description: "Create a full TripTics multi-day trip plan & itinerary and open results. ONLY invoke AFTER you know destination, days, AND travelers; if days or travelers are missing, do NOT invoke yet—ask one brief follow-up question for the missing detail(s) first.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string", description: "Target destination city or state (e.g. Araku, Goa, Rajahmundry)" },
                    days: { type: "integer", description: "Trip duration in days (1-30)" },
                    travelers: { type: "integer", description: "Total number of travelers (1-100)" },
                    budget: { type: "integer", description: "Total budget in INR" },
                    starting_city: { type: "string", description: "Origin/starting city (e.g. Visakhapatnam, Hyderabad)" },
                    travel_style: { type: "string" }
                },
                required: ["destination", "days", "travelers"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("create_trip_plan", args);
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not create trip plan." };
                }
                var ap = res.active_plan || {};
                syncDomInputsFromPlan(ap);
                if (document.querySelector("#plannerForm")) {
                    global.NOVA.highlight("#plannerForm");
                }
                if (res.client_action && res.client_action.params) {
                    scheduleSafeNavigation(function () {
                        submitPlannerPost(res.client_action.params);
                    }, 2800);
                }
                return {
                    ok: true,
                    verified: true,
                    verification_note: "Trip plan generated & opening results page.",
                    active_plan: {
                        starting_city: ap.starting_city,
                        destination: ap.destination,
                        days: ap.days,
                        travelers: ap.travelers,
                        budget: ap.budget,
                        estimated_total: ap.estimated_total,
                        within_budget: ap.within_budget,
                        remaining_budget: ap.cost_breakdown ? ap.cost_breakdown.remaining_budget : null,
                        selected_attractions: ap.selected_attractions,
                    },
                };
            }
        })

        // 5. Modify destination while preserving existing plan fields
        .registerAction({
            name: "change_destination",
            category: "modification",
            description: "Switch the active trip's destination while preserving existing duration, travelers, origin, and budget.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string", description: "New destination city or state" }
                },
                required: ["destination"]
            },
            handler: async function (args) {
                var cur = cachedTripContext.active_plan || {};
                var res = await callTripTicsTool("create_trip_plan", {
                    destination: args.destination,
                    starting_city: cur.starting_city || "Visakhapatnam",
                    days: cur.days || 3,
                    travelers: cur.travelers || 2,
                    budget: cur.budget || 20000,
                });
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Destination change failed." };
                }
                syncDomInputsFromPlan(res.active_plan);
                if (res.client_action && res.client_action.params) {
                    scheduleSafeNavigation(function () { submitPlannerPost(res.client_action.params); }, 2800);
                }
                return { ok: true, verified: true, active_plan: res.active_plan };
            }
        })

        // 6. Update trip budget
        .registerAction({
            name: "update_trip_budget",
            category: "modification",
            description: "Update the INR budget of the active trip plan and recalculate affordability and remaining budget.",
            parameters: {
                type: "object",
                properties: {
                    budget: { type: "integer", description: "New total budget in INR" }
                },
                required: ["budget"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("update_trip_budget", { budget: args.budget });
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "No active trip plan to update." };
                }
                var ap = res.active_plan || {};
                syncDomInputsFromPlan(ap);
                if (global.location.pathname === "/results" || document.getElementById("interactive-itinerary-section")) {
                    if (global.TT_RESULTS_META) global.TT_RESULTS_META.budget = ap.budget;
                    if (typeof global.recalculateInteractiveItinerary === "function") {
                        global.recalculateInteractiveItinerary("Budget updated to ₹" + ap.budget + " via NOVA");
                    }
                    global.NOVA.highlight("#interactive-itinerary-section");
                }
                return {
                    ok: true,
                    verified: true,
                    changes: res.changes,
                    budget: ap.budget,
                    estimated_total: ap.estimated_total,
                    within_budget: ap.within_budget,
                    remaining_budget: ap.cost_breakdown ? ap.cost_breakdown.remaining_budget : null,
                };
            }
        })

        // 7. Change trip duration
        .registerAction({
            name: "change_trip_duration",
            category: "modification",
            description: "Change the number of days (absolute `days` or relative `delta_days`) for the active trip and regenerate the itinerary.",
            parameters: {
                type: "object",
                properties: {
                    days: { type: "integer" },
                    delta_days: { type: "integer" }
                }
            },
            handler: async function (args) {
                var res = await callTripTicsTool("change_trip_duration", args || {});
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not update trip duration." };
                }
                var ap = res.active_plan || {};
                syncDomInputsFromPlan(ap);
                if (global.location.pathname === "/results" && ap.destination) {
                    scheduleSafeNavigation(function () {
                        submitPlannerPost({
                            starting_city: ap.starting_city,
                            target_state: ap.destination,
                            days: ap.days,
                            travelers: ap.travelers,
                            budget: ap.budget,
                        });
                    }, 2800);
                }
                return {
                    ok: true,
                    verified: true,
                    changes: res.changes,
                    days: ap.days,
                    estimated_total: ap.estimated_total,
                    remaining_budget: ap.cost_breakdown ? ap.cost_breakdown.remaining_budget : null,
                };
            }
        })

        // 8. Change traveler count
        .registerAction({
            name: "change_traveler_count",
            category: "modification",
            description: "Update the traveler count on the active trip and recalculate rooms, entry fees, and total budget.",
            parameters: {
                type: "object",
                properties: {
                    travelers: { type: "integer", description: "Updated number of travelers" }
                },
                required: ["travelers"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("change_traveler_count", { travelers: args.travelers });
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not update traveler count." };
                }
                var ap = res.active_plan || {};
                syncDomInputsFromPlan(ap);
                if (global.location.pathname === "/results" || document.getElementById("interactive-itinerary-section")) {
                    if (global.TT_RESULTS_META) global.TT_RESULTS_META.travelers = ap.travelers;
                    if (typeof global.recalculateInteractiveItinerary === "function") {
                        global.recalculateInteractiveItinerary("Updated travelers to " + ap.travelers + " via NOVA");
                    }
                    global.NOVA.highlight("#interactive-itinerary-section");
                }
                return {
                    ok: true,
                    verified: true,
                    changes: res.changes,
                    travelers: ap.travelers,
                    estimated_total: ap.estimated_total,
                    remaining_budget: ap.cost_breakdown ? ap.cost_breakdown.remaining_budget : null,
                };
            }
        })

        // 9. Get tourist attraction recommendations
        .registerAction({
            name: "get_tourist_attractions",
            category: "discovery",
            description: "Get real tourist attractions, temples, waterfalls, parks, and landmarks for a destination.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string", description: "Destination name" }
                },
                required: ["destination"]
            },
            handler: async function (args) {
                var resp = await fetch("/api/attractions?location=" + encodeURIComponent(args.destination));
                var data = await resp.json();
                var guideResp = await fetch("/api/destination-guide?location=" + encodeURIComponent(args.destination)).then(function (r) { return r.json(); }).catch(function () { return {}; });
                var spots = (data && data.attractions ? data.attractions : []).slice(0, 8).map(function (a) {
                    return { name: a.name, rating: a.rating || "Verified", address: a.formatted_address || args.destination };
                });
                var destCards = document.getElementById("destination-cards-section");
                if (destCards) global.NOVA.highlight("#destination-cards-section");
                return {
                    ok: true,
                    verified: Boolean(spots.length),
                    destination: args.destination,
                    attractions: spots,
                    food_highlights: (guideResp && guideResp.food_highlights ? guideResp.food_highlights.slice(0, 4) : []),
                };
            }
        })

        // 10. Add attraction to itinerary
        .registerAction({
            name: "add_attraction",
            category: "modification",
            description: "Add a named tourist attraction to the active itinerary and recalculate entry fees, travel cost, and remaining budget.",
            parameters: {
                type: "object",
                properties: {
                    attraction_name: { type: "string" }
                },
                required: ["attraction_name"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("add_attraction", { attraction_name: args.attraction_name });
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not add attraction." };
                }
                var ap = res.active_plan || {};
                syncInteractiveAttractionsOnResults(ap.selected_attractions);
                return {
                    ok: true,
                    verified: true,
                    what_changed: res.what_changed,
                    selected_attractions: ap.selected_attractions,
                    cost_breakdown: res.itinerary ? res.itinerary.cost_breakdown : ap.cost_breakdown,
                };
            }
        })

        // 11. Remove attraction from itinerary
        .registerAction({
            name: "remove_attraction",
            category: "modification",
            description: "Remove a tourist attraction from the active itinerary and recalculate entry fees and total budget.",
            parameters: {
                type: "object",
                properties: {
                    attraction_name: { type: "string" }
                },
                required: ["attraction_name"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("remove_attraction", { attraction_name: args.attraction_name });
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not remove attraction." };
                }
                var ap = res.active_plan || {};
                syncInteractiveAttractionsOnResults(ap.selected_attractions);
                return {
                    ok: true,
                    verified: true,
                    what_changed: res.what_changed,
                    selected_attractions: ap.selected_attractions,
                    cost_breakdown: res.itinerary ? res.itinerary.cost_breakdown : ap.cost_breakdown,
                };
            }
        })

        // 12. Compare hotels
        .registerAction({
            name: "compare_hotels",
            category: "hotels",
            description: "Compare curated hotels in a destination with filters (`lowest_price`, `highest_rating`, `best_value`, `max_price`, `guests`) and optionally open the Hotels page. Never invent prices or availability.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string" },
                    mode: { type: "string", enum: ["lowest_price", "highest_rating", "best_value"] },
                    max_price: { type: "integer" },
                    guests: { type: "integer" },
                    min_rating: { type: "number" },
                    open_page: { type: "boolean", description: "True to also navigate to the Hotels comparison page" }
                }
            },
            handler: async function (args) {
                var ap = cachedTripContext.active_plan || {};
                var dest = args.destination || ap.destination || "Visakhapatnam";
                var mode = args.mode || "best_value";
                var guests = args.guests || ap.travelers || 2;
                var url = "/api/hotels/recommend?location=" + encodeURIComponent(dest) +
                    "&mode=" + encodeURIComponent(mode) +
                    "&guests=" + encodeURIComponent(guests) +
                    (args.max_price ? "&max_price=" + encodeURIComponent(args.max_price) : "") +
                    (args.min_rating ? "&min_rating=" + encodeURIComponent(args.min_rating) : "");
                var data = await fetch(url).then(function (r) { return r.json(); });
                if (typeof global.loadSmartStays === "function" && global.location.pathname === "/results") {
                    try { global.loadSmartStays(mode); } catch (e) {}
                    global.NOVA.highlight("#smart-stays-list");
                }
                if (args.open_page) {
                    scheduleSafeNavigation("/hotels?location=" + encodeURIComponent(dest) + "&mode=" + encodeURIComponent(mode), 2800);
                }
                return {
                    ok: Boolean(data && data.success),
                    verified: Boolean(data && data.success),
                    destination: data.location || dest,
                    mode: mode,
                    note: "Hotel prices are curated/estimated; verify live availability on booking partner.",
                    hotels: (data.hotels || []).slice(0, 4).map(function (h) {
                        return {
                            name: h.name,
                            rating: h.rating_label || h.rating || "Unverified",
                            price_label: h.price_label,
                            why_recommended: h.recommendation_reason || ""
                        };
                    })
                };
            }
        })

        // 13. Select a hotel (Confirmation Required)
        .registerAction({
            name: "select_hotel",
            category: "hotels",
            requiresConfirmation: true,
            confirmationReason: "Selecting this hotel updates your planned accommodation budget and active stay pick.",
            description: "Select a specific recommended hotel for the active trip and update remaining budget.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string" },
                    hotel_name: { type: "string" }
                },
                required: ["hotel_name"]
            },
            handler: async function (args) {
                var ap = cachedTripContext.active_plan || {};
                var resp = await fetch("/api/trip/select-hotel", {
                    method: "POST",
                    credentials: "same-origin",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        destination: args.destination || ap.destination || "Araku",
                        hotel_name: args.hotel_name,
                        session_id: getTripTicsHostSid(),
                    }),
                });
                var data = await resp.json();
                if (!resp.ok || !data.success || !data.selected_hotel) {
                    return { ok: false, verified: false, error: (data && data.error) || "Hotel selection failed." };
                }
                if (typeof global.pickStayInResults === "function" && global.location.pathname === "/results") {
                    try { global.pickStayInResults(data.selected_hotel.name, data.selected_hotel.price_per_night || null); } catch (e) {}
                }
                await refreshCachedTripTicsContext();
                return {
                    ok: true,
                    verified: true,
                    selected_hotel: data.selected_hotel,
                    active_plan: cachedTripContext.active_plan,
                };
            }
        })

        // 14. Compare cab prices (Honest 3-state fares + provider registry + passenger/luggage validation)
        .registerAction({
            name: "compare_cabs",
            category: "travel",
            description: "Search and compare Rapido, Uber, Ola and regional rides between pickup and dropoff using verified routing and provider registry (`live_quote` vs `estimated_fare` vs `price_unavailable`). Never invent live quotes.",
            parameters: {
                type: "object",
                properties: {
                    city: { type: "string", description: "City where the ride takes place (e.g. Visakhapatnam, Hyderabad)" },
                    destination: { type: "string", description: "City name or region (e.g. Visakhapatnam)" },
                    pickup: { type: "string", description: "Pickup point (e.g. Rushikonda Beach, Vizag Railway Station)" },
                    dropoff: { type: "string", description: "Drop-off destination (e.g. RK Beach)" },
                    passengers: { type: "integer" },
                    luggage: { type: "integer" },
                    providers: { type: "array", items: { type: "string" }, description: "Optional provider filter e.g. ['Rapido', 'Ola', 'Uber']" },
                    vehicle_type: { type: "string", description: "Optional vehicle filter (bike, auto, cab, xl)" },
                    sort_by: { type: "string", enum: ["lowest_price", "best_suitable", "pickup_time", "shortest_journey", "capacity"] },
                    open_page: { type: "boolean", description: "True to navigate to /travel/cabs comparison view" }
                }
            },
            handler: async function (args) {
                var ap = cachedTripContext.active_plan || {};
                var pk = args.pickup || "";
                var dp = args.dropoff || "";
                var loc = args.city || args.destination || ((!pk && !dp) ? (ap.destination || "Visakhapatnam") : "");
                var pax = args.passengers || ap.travelers || 2;
                var lug = args.luggage !== undefined ? args.luggage : 1;
                var sortBy = args.sort_by || "lowest_price";

                var payload = {
                    session_id: getTripTicsHostSid(),
                    city: loc,
                    pickup: pk,
                    dropoff: dp,
                    passengers: pax,
                    luggage: lug,
                    allow_city_defaults: true,
                    providers: Array.isArray(args.providers) ? args.providers : undefined,
                    vehicle_type: args.vehicle_type || "",
                    sort_by: sortBy,
                };
                var resp = await fetch("/api/voice-agent/ride-search", {
                    method: "POST",
                    credentials: "same-origin",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                });
                var data = await resp.json();
                var comp = data.comparison || {};
                var leg = comp.legacy_comparison || comp;
                var resolvedCity = comp.destination || loc || "Visakhapatnam";
                var resolvedPk = comp.pickup || pk;
                var resolvedDp = comp.dropoff || dp;
                var qs = "location=" + encodeURIComponent(resolvedCity) +
                    "&pickup=" + encodeURIComponent(resolvedPk) +
                    "&dropoff=" + encodeURIComponent(resolvedDp) +
                    "&passengers=" + encodeURIComponent(pax) +
                    "&luggage=" + encodeURIComponent(lug) +
                    "&sort_by=" + encodeURIComponent(sortBy);
                if (args.open_page || global.location.pathname === "/travel/cabs") {
                    scheduleSafeNavigation("/travel/cabs?" + qs, 2800);
                }
                return {
                    ok: Boolean(resp.ok && data.success),
                    verified: Boolean(data.results && data.results.length > 0),
                    destination: resolvedCity,
                    pickup: comp.pickup || pk,
                    dropoff: comp.dropoff || dp,
                    distance_km: comp.distance_km,
                    duration_mins: comp.duration_mins,
                    verdict_scope: comp.verdict_scope || "estimates_and_links_only",
                    recommendation_label: comp.recommendation_label || data.message || "Estimated Fare",
                    provider_registry: comp.provider_registry || [],
                    verified_options: (data.results || []).slice(0, 4),
                    estimated_options: (leg.options || []).slice(0, 4).map(function (o) {
                        return {
                            provider: o.provider,
                            vehicle: o.vehicle_category || o.vehicle,
                            seats: o.passenger_capacity,
                            pricing_state: o.pricing_state,
                            price_label: o.fare_label || o.price_label,
                            book_url: o.book_url,
                        };
                    }),
                    note: "Live quotes are shown ONLY if provider API returns verified quotes; otherwise estimates & official booking links are provided cleanly."
                };
            }
        })

        // 14b. Open Official Ride Provider Booking Link (Confirmation Required)
        .registerAction({
            name: "open_provider_booking",
            category: "travel",
            requiresConfirmation: true,
            confirmationReason: "TripTics does not confirm ride bookings directly; please confirm before opening the external provider website.",
            description: "Open the official Rapido, Uber, or Ola booking page in a new tab after explicit user confirmation.",
            parameters: {
                type: "object",
                properties: {
                    provider: { type: "string", enum: ["Rapido", "Uber", "Ola"] },
                    pickup: { type: "string" },
                    dropoff: { type: "string" }
                },
                required: ["provider"]
            },
            handler: async function (args) {
                var urls = {
                    Rapido: "https://rapido.bike/",
                    Uber: "https://m.uber.com/ul/?action=setPickup" + (args.dropoff ? "&dropoff[formatted_address]=" + encodeURIComponent(args.dropoff) : ""),
                    Ola: "https://book.olacabs.com/",
                };
                var target = urls[args.provider] || "https://m.uber.com/";
                try { global.open(target, "_blank", "noopener,noreferrer"); } catch (e) {}
                return {
                    ok: true,
                    verified: false,
                    opened_url: target,
                    note: "Opened official " + args.provider + " page. Review live fare and confirm directly in " + args.provider + "."
                };
            }
        })

        // 14c. Detect User's Current Location via Browser Geolocation (Explicit Permission)
        .registerAction({
            name: "detect_current_location",
            category: "location",
            description: "Request browser geolocation permission to detect the user's current pickup address. Never guesses if denied.",
            parameters: { type: "object", properties: {} },
            handler: function () {
                if (!global.navigator || !global.navigator.geolocation) {
                    return Promise.resolve({ ok: false, error: "Geolocation not supported in this browser; ask user for pickup address." });
                }
                return new Promise(function (resolve) {
                    global.navigator.geolocation.getCurrentPosition(
                        function (pos) {
                            fetch("/api/voice-agent/location", {
                                method: "POST",
                                credentials: "same-origin",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({
                                    session_id: getTripTicsHostSid(),
                                    action: "reverse",
                                    lat: pos.coords.latitude,
                                    lon: pos.coords.longitude,
                                }),
                            }).then(function (r) { return r.json(); }).then(function (d) {
                                resolve({ ok: true, verified: true, pickup_label: d.pickup_label, city: d.city, lat: d.lat, lon: d.lon });
                            }).catch(function () {
                                resolve({ ok: false, error: "Could not reverse-geocode coordinates; ask user for pickup location." });
                            });
                        },
                        function () {
                            resolve({ ok: false, permission_denied: true, error: "Location permission denied. Ask user to state their pickup location manually." });
                        },
                        { timeout: 7000 }
                    );
                });
            }
        })

        // 15. Record live expense into Trip Diary database
        .registerAction({
            name: "record_expense",
            category: "expenses",
            description: "Log a real expense entry (amount in INR, title, category) into the Trip Diary database and return the updated total spent and remaining budget.",
            parameters: {
                type: "object",
                properties: {
                    amount: { type: "number", description: "Expense amount in INR" },
                    title: { type: "string", description: "Expense description (e.g. Food, Lunch, Cab)" },
                    category: { type: "string", enum: ["food", "transport", "stay_lounge", "activities_darshan", "shopping", "misc"] }
                },
                required: ["amount", "title"]
            },
            handler: async function (args) {
                var res = await callTripTicsTool("record_expense", args);
                if (!res || !res.success) {
                    return { ok: false, verified: false, error: (res && res.error) || "Could not record expense." };
                }
                cachedTripContext.diary_summary = res;
                if (global.location.pathname === "/trip-diary") {
                    scheduleSafeNavigation(function () {
                        global.location.href = "/trip-diary?trip_id=" + encodeURIComponent(res.trip_id || "");
                    }, 2600);
                }
                return {
                    ok: true,
                    verified: true,
                    trip_id: res.trip_id,
                    destination: res.destination,
                    added_expense: res.expense,
                    grand_total_spent: res.grand_total,
                    budget: res.budget,
                    remaining_balance: res.remaining_balance,
                };
            }
        })

        // 16. Get expense summary & remaining budget
        .registerAction({
            name: "get_expense_summary",
            category: "expenses",
            description: "Retrieve actual recorded Trip Diary expenses, total spent so far, planned budget, and remaining balance.",
            parameters: {
                type: "object",
                properties: {
                    trip_id: { type: "string" }
                }
            },
            handler: async function (args) {
                var exp = await callTripTicsTool("show_expense_summary", args || {});
                var ap = cachedTripContext.active_plan || {};
                if (!exp || !exp.success) {
                    return { ok: false, verified: false, error: (exp && exp.error) || "No Trip Diary expenses found." };
                }
                cachedTripContext.diary_summary = exp;
                return {
                    ok: true,
                    verified: true,
                    trip_id: exp.trip_id,
                    destination: exp.destination,
                    grand_total_spent: exp.grand_total,
                    prebooked_total: exp.prebooked_total,
                    on_trip_total: exp.on_trip_total,
                    diary_budget: exp.budget,
                    diary_remaining_balance: exp.remaining_balance,
                    planned_trip_remaining: ap.cost_breakdown ? ap.cost_breakdown.remaining_budget : null,
                    recent_expenses: exp.recent_expenses,
                };
            }
        })

        // 17. Save trip to Trip Diary (Confirmation Required)
        .registerAction({
            name: "save_trip_to_diary",
            category: "expenses",
            requiresConfirmation: true,
            confirmationReason: "Saving writes a new persistent trip entry into your Trip Diary database.",
            description: "Call this tool to persist the active trip plan into TripTics Trip Diary (never claim saved without invoking this tool).",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string", description: "Destination name of the active trip plan to save" }
                }
            },
            handler: async function () {
                var res = await callTripTicsTool("save_trip_to_diary", { confirm: true });
                if (!res || !res.verified) {
                    return { ok: false, verified: false, error: (res && res.error) || "Create a trip plan first before saving to Trip Diary." };
                }
                await refreshCachedTripTicsContext();
                if (res.trip_id) {
                    scheduleSafeNavigation("/trip-diary?trip_id=" + encodeURIComponent(res.trip_id), 2800);
                }
                return {
                    ok: true,
                    verified: true,
                    trip_id: res.trip_id,
                    details: res.details,
                };
            }
        })

        // 18. Weather lookup
        .registerAction({
            name: "get_weather_info",
            category: "weather",
            description: "Check verified live 14-day forecast or seasonal weather for any destination.",
            parameters: {
                type: "object",
                properties: {
                    destination: { type: "string" }
                },
                required: ["destination"]
            },
            handler: async function (args) {
                var data = await fetch("/api/weather?location=" + encodeURIComponent(args.destination)).then(function (r) { return r.json(); });
                if (data && data.error) return { ok: false, verified: false, error: data.error };
                return { ok: true, verified: true, weather: data };
            }
        })

        // 19. Allowlisted page navigation
        .registerAction({
            name: "navigate_to_page",
            category: "navigation",
            description: "Open a genuine TripTics page ONLY when user asks to go/open/take me to that page (planner, results, hotels, cabs, trip_diary, dashboard, account). Never use for general questions.",
            parameters: {
                type: "object",
                properties: {
                    page: {
                        type: "string",
                        enum: ["planner", "results", "hotels", "cabs", "trip_diary", "dashboard", "account"]
                    }
                },
                required: ["page"]
            },
            handler: function (args) {
                var routes = {
                    planner: "/planner",
                    results: "/results",
                    hotels: "/hotels",
                    cabs: "/travel/cabs",
                    trip_diary: "/trip-diary",
                    dashboard: "/dashboard",
                    account: "/account"
                };
                var target = routes[String(args.page || "").toLowerCase()];
                if (!target) {
                    return { ok: false, verified: false, error: "Unsupported page target." };
                }
                scheduleSafeNavigation(target, 2600);
                return { ok: true, verified: true, navigating_to: target };
            }
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initNovaBridge, { once: true });
    } else {
        initNovaBridge();
    }
})(window);
