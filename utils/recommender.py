# ============================================================
# utils/recommender.py  –  TripTics Recommendation Engine
# ============================================================
import pandas as pd
from datetime import datetime
from utils.universal_generator import generate_universal_destination


def _safe_get(row, col, default=''):
    """
    Safely reads a column from a pandas Series row.
    Returns `default` if the column is missing or the value is NaN.
    """
    try:
        val = row[col]
        return default if (val != val) else val   # val != val is True for NaN
    except (KeyError, TypeError):
        return default


def calculate_trip_cost(row, days, travelers):
    """
    Calculates a full cost breakdown for one destination row.

    Formula:
        total = travel + (hotel × days) + (food × travelers × days) + (local_transport × days)

    All inputs are cast to float first so a stray string value cannot
    crash the app at runtime.
    """
    travel_cost     = float(row['Avg_Travel_Cost'])
    hotel_cost      = float(row['Avg_Hotel_Per_Day'])     * days
    food_cost       = float(row['Avg_Food_Per_Day_Per_Person']) * travelers * days
    local_transport = float(row['Avg_Local_Travel_Per_Day'])    * days
    shopping_cost   = float(row.get('Avg_Shopping_Cost', 0)) * travelers

    total_cost = int(travel_cost + hotel_cost + food_cost + local_transport + shopping_cost)

    return {
        'total':           total_cost,
        'travel':          int(travel_cost),
        'hotel':           int(hotel_cost),
        'food':            int(food_cost),
        'local_transport': int(local_transport),
        'shopping':        int(shopping_cost)
    }


def score_destination(row, costs, budget, days, trip_type, budget_style):
    """
    Rule-based scoring – gives a score out of 100 to each destination.

    Point allocation (easy to explain in a viva):
        30 pts  – Trip type match
        25 pts  – How comfortably the destination fits within budget
        25 pts  – Days relevance (user days ≈ Recommended_Days)
        20 pts  – Budget_Level matches the preferred style

    Higher score = better recommendation for the given inputs.
    """
    score = 0

    # ── 1. Trip type match (30 pts) ──────────────────────────────────────────
    dest_type = str(row['Type']).strip().lower()
    if trip_type.lower() == 'all':
        score += 20          # Partial credit: user has no specific preference
    elif dest_type == trip_type.lower():
        score += 30          # Full marks: exact match

    # ── 2. Budget fit comfort (25 pts) ───────────────────────────────────────
    # We reward destinations that use a meaningful share of the budget.
    # A ₹50,000 budget trip that costs only ₹1,000 is a poor recommendation.
    if budget > 0:
        usage_ratio = costs['total'] / budget
        if 0.75 <= usage_ratio <= 1.0:
            score += 25      # Great fit – uses 75–100 % of budget
        elif 0.50 <= usage_ratio < 0.75:
            score += 18      # Good – leaves decent amount unused
        elif 0.30 <= usage_ratio < 0.50:
            score += 10      # Okay – quite cheap relative to budget
        else:
            score += 4       # Very cheap – probably not the best match

    # ── 3. Days relevance (25 pts) ───────────────────────────────────────────
    try:
        rec_days = int(float(_safe_get(row, 'Recommended_Days', days)))
    except (ValueError, TypeError):
        rec_days = days

    day_diff = abs(days - rec_days)
    if day_diff == 0:
        score += 25          # Perfect match
    elif day_diff == 1:
        score += 18          # One day off – very close
    elif day_diff == 2:
        score += 10          # Two days off – acceptable
    else:
        score += 3           # Too far off the recommended duration

    # ── 4. Budget level style match (20 pts) ─────────────────────────────────
    # Budget_Level in the CSV is capitalized ('Low', 'Medium', 'High')
    # after data_loader normalizes it. budget_style from the form is lowercase.
    dest_level = str(_safe_get(row, 'Budget_Level', '')).lower()
    if budget_style.lower() == 'all':
        score += 10          # Partial credit: no preference
    elif dest_level == budget_style.lower():
        score += 20          # Exact style match
    elif {dest_level, budget_style.lower()} == {'low', 'medium'}:
        score += 8           # Adjacent levels – still acceptable

    return score


def generate_reason(row, costs, budget, days):
    """
    Generates a human-readable recommendation note based on real data values.
    Shows budget usage percentage, crowd info, and trip type with an emoji.
    """
    dest_type    = str(row['Type']).strip().lower()
    budget_level = str(_safe_get(row, 'Budget_Level', '')).capitalize()
    crowd        = str(_safe_get(row, 'Crowd_Level', '')).lower()
    remaining    = budget - costs['total']

    # Guard against zero budget (shouldn't happen after app.py validation, but be safe)
    usage_pct = int((costs['total'] / budget) * 100) if budget > 0 else 0

    if usage_pct >= 85:
        fit_note = f"fits your ₹{budget:,} budget almost perfectly"
    elif usage_pct >= 60:
        fit_note = f"comfortably within budget with ₹{remaining:,} to spare"
    else:
        fit_note = f"budget-saver – costs only ₹{costs['total']:,} of your ₹{budget:,}"

    type_emojis = {
        'beach': '🏖️', 'hill': '🏔️', 'nature': '🌿',
        'temple': '🛕', 'city': '🏙️'
    }
    emoji = type_emojis.get(dest_type, '📍')

    crowd_note = ""
    if crowd == 'low':
        crowd_note = " Fewer crowds – ideal for a relaxed trip."
    elif crowd == 'high':
        crowd_note = " Very popular – consider booking hotels early."

    return f"{emoji} {budget_level}-budget {dest_type} trip – {fit_note}.{crowd_note}"


def build_suggestions(alternatives, budget, days, travelers):
    """
    Builds plain-English suggestions for the no-match case.
    
    Tells the user:
      - How much extra budget is needed to reach the cheapest alternative.
      - How many days they should reduce to potentially fit within budget.
      - To widen their type/style filters.
    """
    suggestions = []
    if not alternatives:
        return suggestions

    cheapest_alt = alternatives[0]
    extra_needed = cheapest_alt['Total_Cost'] - budget

    if extra_needed > 0:
        suggestions.append(
            f"Increase your budget by ₹{extra_needed:,} to afford {cheapest_alt['Destination']} "
            f"(cheapest alternative at ₹{cheapest_alt['Total_Cost']:,})."
        )

    # Calculate how much could be saved by cutting one day
    # Daily cost = (hotel + food + local transport) / days  (travel is one-time, excluded)
    if days > 1 and days > 0:
        daily_running = (cheapest_alt['Hotel_Cost'] +
                         cheapest_alt['Food_Cost'] +
                         cheapest_alt['Local_Transport']) / days
        saving_per_day = int(daily_running)
        if saving_per_day > 0:
            suggestions.append(
                f"Reducing your trip by 1 day could save approximately ₹{saving_per_day:,}/day."
            )

    suggestions.append(
        "Try selecting 'Any Type' or 'Any Style' in the filters to see more destinations."
    )
    return suggestions


def recommend_destinations(df, budget, days, travelers, trip_type='all', budget_style='all', target_state='all', starting_city='', outbound_transport='any', return_transport='any', travel_date=None):
    """
    Main recommendation function.

    Workflow:
      1. Filter by target state if selected.
      2. For every destination, calculate exact trip cost.
      3. Score it using the 100-point rule-based engine.
      4. Separate into 'matches' (within budget) and 'alternatives' (over budget).
      5. Return all matching destinations.
         If no matches, return top 3 cheapest alternatives + helpful suggestions.

    Returns a dict with keys: 'matches', 'alternatives', 'suggestions'.
    """
    if df.empty:
        return {'matches': [], 'alternatives': [], 'suggestions': []}

    # Filter by search string if requested
    if target_state and target_state.lower() != 'all' and target_state.lower() != 'anywhere in the world':
        from utils.hotel_generator import normalize_location
        search_term = normalize_location(target_state)
        
        # First attempt an exact match to prevent 'Bali' from matching 'Mahabalipuram'
        exact_match_df = df[(df['State'].str.lower() == search_term) | 
                            (df['Destination'].str.lower() == search_term)]
        
        if not exact_match_df.empty:
            df = exact_match_df
        else:
            # Fallback to partial match if no exact match exists
            df = df[df['State'].str.lower().str.contains(search_term, na=False) | 
                    df['Destination'].str.lower().str.contains(search_term, na=False)]
        
        if df.empty:
            # Fallback to Universal Generator
            univ_data = generate_universal_destination(target_state)
            if univ_data:
                # We have dynamically generated rows for this location!
                df = pd.DataFrame(univ_data['rows'])
                df.attrs['dynamic_state_info'] = univ_data['state_info']
            else:
                # Return empty early if search has no results and isn't a valid Wikipedia location
                return {'matches': [], 'alternatives': [], 'suggestions': ["No destinations available in the selected state."]}

    scored = []

    for _, row in df.iterrows():
        # Generate the precise image query based on user specifications
        destination = str(row['Destination']).strip()
        state = str(row['State']).strip()
        dest_type = str(row['Type']).strip().lower()
        
        # Keyword mapping to get 2-4 travel-visual keywords
        keywords_map = {
            'beach': 'ocean coastal relaxing',
            'hill': 'mountain scenic view',
            'nature': 'forest landscape greenery',
            'temple': 'spiritual architecture heritage',
            'city': 'urban street skyline',
            'historical': 'heritage monument ancient',
            'adventure': 'outdoor action extreme'
        }
        keywords = keywords_map.get(dest_type, f"{dest_type} sightseeing")
        
        # Most data is Indian, but handle global properly
        country = "India"
        if state and state.lower() not in ["andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh", "uttarakhand", "west bengal", "delhi", "jammu and kashmir", "ladakh", "puducherry", "andaman and nicobar islands", "chandigarh", "dadra and nagar haveli and daman and diu", "lakshadweep"]:
            country = ""

        # Construct the final query
        query_parts = [destination, state, country, keywords, "travel photography"]
        image_query = " ".join([p for p in query_parts if p])

        # Populate authentic destination waterparks, theme parks, zoos, wildlife & cascades
        kids_activities = []
        family_friendly = _safe_get(row, 'Family_Friendly', '')
        if family_friendly == 'Yes':
            from utils.destination_guide import get_destination_master_guide
            from utils.image_fetcher import fast_exact_lookup
            spot_guide = get_destination_master_guide(destination, state, 1).get('tourist_spots', {})
            seen_act = set()
            real_acts = []
            for act_cat in ('fun_zones_waterparks', 'zoo_wildlife', 'waterfalls', 'parks_botanical'):
                for sp in spot_guide.get(act_cat, []):
                    nm = (sp.get('name') or '').strip()
                    if nm and nm.lower() not in seen_act:
                        seen_act.add(nm.lower())
                        real_acts.append((nm, sp.get('landmark') or f"{destination}, {state}", act_cat))
            if len(real_acts) < 3:
                for fallback_cat in ('beaches_lakes', 'hills_viewpoints', 'heritage_monuments', 'temples'):
                    for sp in spot_guide.get(fallback_cat, []):
                        nm = (sp.get('name') or '').strip()
                        if nm and nm.lower() not in seen_act:
                            seen_act.add(nm.lower())
                            real_acts.append((nm, sp.get('landmark') or f"{destination}, {state}", fallback_cat))
                        if len(real_acts) >= 4:
                            break
                    if len(real_acts) >= 4:
                        break
            for nm, lm, act_cat in real_acts[:6]:
                hit = fast_exact_lookup(f"{nm} {destination}", limit=1)
                exact_url = hit['urls'][0] if hit and hit.get('urls') else ''
                kids_activities.append({
                    'name': nm,
                    'image': exact_url,
                    'has_exact_photo': bool(exact_url),
                    'category': act_cat,
                    'location': lm,
                    'rating': 'Verified Attraction'
                })

        from utils.transport_generator import generate_transport
        from utils.currency import get_currency_info
        from utils.budget_engine import calculate_comprehensive_budget
        from utils.weather_service import get_weather_forecast
        
        # Check if the state is outside India to definitively flag as international
        indian_states = ["andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh", "uttarakhand", "west bengal", "delhi", "jammu and kashmir", "ladakh", "puducherry", "andaman and nicobar islands", "chandigarh", "dadra and nagar haveli and daman and diu", "lakshadweep"]
        is_international = state and state.lower() not in indian_states
        
        if get_currency_info(state)['code'] != 'INR':
            is_international = True
            
        outbound_options = []
        return_options = []
        
        if starting_city:
            outbound_options = generate_transport(starting_city, destination, outbound_transport, is_return=False, is_international=is_international, travel_date=travel_date)
            return_options = generate_transport(destination, starting_city, return_transport, is_return=True, is_international=is_international, travel_date=travel_date)

        # Instant seasonal climate normals during ranking
        best_season_val = _safe_get(row, 'Best_Season', 'Winter')
        from utils.weather_service import SEASONAL_NORMALS
        s_norm = SEASONAL_NORMALS.get(best_season_val.title(), SEASONAL_NORMALS['Winter'])
        weather_info = {
            'destination': destination,
            'summary': f"{s_norm['icon']} {s_norm['condition']} (Typical {best_season_val}: {s_norm['temp_high']}°C / {s_norm['temp_low']}°C)",
            'is_live_forecast': False,
            'temp_max': s_norm['temp_high'],
            'temp_min': s_norm['temp_low'],
            'condition': s_norm['condition'],
            'icon': s_norm['icon'],
            'best_season': best_season_val
        }

        # Smart Budget Engine (adapts transport mode & tier within realistic floors if baseline exceeds budget)
        base_hotel = float(row.get('Avg_Hotel_Per_Day', 2000))
        base_food = float(row.get('Avg_Food_Per_Day_Per_Person', 600))
        base_local = float(row.get('Avg_Local_Travel_Per_Day', 400))
        base_shop = float(row.get('Avg_Shopping_Cost', 1000))

        chosen_out = outbound_options[0] if outbound_options else None
        chosen_ret = return_options[0] if return_options else None

        budget_report = calculate_comprehensive_budget(
            days=days,
            travelers=travelers,
            user_budget=budget,
            avg_hotel_per_day=base_hotel,
            avg_food_per_day_per_person=base_food,
            avg_local_travel_per_day=base_local,
            avg_shopping_per_person=base_shop,
            outbound_option=chosen_out,
            return_option=chosen_ret,
            currency="INR"
        )

        if budget > 0 and budget_report['total_cost'] > budget:
            # 1. Pick budget-appropriate non-flight transport (Train preferred, else Bus, else cheapest) when user chose 'any'/'all'
            if (not outbound_transport or outbound_transport.lower() in ('any', 'all')) and outbound_options:
                pref_order = {'train': 0, 'bus': 1, 'flight': 2, 'cab': 3}
                out_sorted = sorted(
                    outbound_options,
                    key=lambda o: (pref_order.get(str(o.get('mode', '')).lower(), 4), float(o.get('price', 999999)))
                )
                chosen_out = out_sorted[0]
                outbound_options = [chosen_out] + [o for o in outbound_options if o is not chosen_out]
            if (not return_transport or return_transport.lower() in ('any', 'all')) and return_options:
                pref_order = {'train': 0, 'bus': 1, 'flight': 2, 'cab': 3}
                ret_sorted = sorted(
                    return_options,
                    key=lambda o: (pref_order.get(str(o.get('mode', '')).lower(), 4), float(o.get('price', 999999)))
                )
                chosen_ret = ret_sorted[0]
                return_options = [chosen_ret] + [o for o in return_options if o is not chosen_ret]

            budget_report = calculate_comprehensive_budget(
                days=days,
                travelers=travelers,
                user_budget=budget,
                avg_hotel_per_day=base_hotel,
                avg_food_per_day_per_person=base_food,
                avg_local_travel_per_day=base_local,
                avg_shopping_per_person=base_shop,
                outbound_option=chosen_out,
                return_option=chosen_ret,
                currency="INR"
            )

            # 2. If domestic trip still exceeds target, adapt stay/food/shopping down to budget-tier India floors
            if not is_international and budget_report['total_cost'] > budget:
                import math as _math
                nights_cnt = max(0, days - 1)
                rooms_cnt = _math.ceil(travelers / 2.0)
                travel_total = budget_report['breakdown'][0]['amount'] + budget_report['breakdown'][1]['amount']
                # Leave a slight rounding safety margin so 10% reserve doesn't overshoot target by a few hundred rupees
                target_subtotal = max(0.0, (budget / 1.10) - travel_total - max(100.0, budget * 0.015))
                # Cap luxury shopping first before touching essentials
                capped_shop = min(base_shop, 500.0)
                non_shop_base = (
                    (base_hotel * nights_cnt * rooms_cnt)
                    + (base_food * travelers * days)
                    + (base_local * days)
                )
                rem_after_shop = max(0.0, target_subtotal - (capped_shop * travelers))
                scale = min(1.0, rem_after_shop / non_shop_base) if non_shop_base > 0 else 1.0
                fit_hotel = max(min(base_hotel, 1100.0), int(base_hotel * scale))
                fit_food = max(min(base_food, 400.0), int(base_food * scale))
                fit_local = max(min(base_local, 250.0), int(base_local * scale))
                fit_shop = max(min(capped_shop, 250.0), int(capped_shop * scale))
                budget_report = calculate_comprehensive_budget(
                    days=days,
                    travelers=travelers,
                    user_budget=budget,
                    avg_hotel_per_day=fit_hotel,
                    avg_food_per_day_per_person=fit_food,
                    avg_local_travel_per_day=fit_local,
                    avg_shopping_per_person=fit_shop,
                    outbound_option=chosen_out,
                    return_option=chosen_ret,
                    currency="INR"
                )

        costs = {
            'total': budget_report['total_cost'],
            'travel': budget_report['breakdown'][0]['amount'] + budget_report['breakdown'][1]['amount'],
            'hotel': budget_report['breakdown'][2]['amount'],
            'food': budget_report['breakdown'][3]['amount'],
            'local_transport': budget_report['breakdown'][4]['amount'],
            'shopping': budget_report['breakdown'][6]['amount']
        }
            
        score = score_destination(row, costs, budget, days, trip_type, budget_style)
        reason = generate_reason(row, costs, budget, days)

        attractions_val = _safe_get(row, 'Attractions', '')
        if 'araku' in destination.lower() or 'aruku' in destination.lower():
            attractions_val = "Araku Pinery, Coffee Museum, Borra Caves, Padmapuram Gardens, Galikonda View Point, Cheparai Waterfalls, Madagada Sunrise View Point, Kothapalli Waterfalls, Tribal Museum, Katiki Waterfalls"

        import re
        from utils.geography import get_distance
        distance_km = 0
        if starting_city:
            distance_km = get_distance(starting_city, destination)

        scored.append({
            'Destination':      row['Destination'],
            'dest_id':          re.sub(r'[^a-zA-Z0-9_]', '', str(row['Destination']).replace(' ', '_')),
            'State':            row['State'],
            'Type':             row['Type'],
            'Distance_km':      distance_km,
            'Total_Cost':       costs['total'],
            'Travel_Cost':      costs['travel'],
            'Hotel_Cost':       costs['hotel'],
            'Food_Cost':        costs['food'],
            'Local_Transport':  costs['local_transport'],
            'Shopping_Cost':    costs['shopping'],
            'Score':            score,
            'Reason':           reason,
            'Crowd_Level':      _safe_get(row, 'Crowd_Level', ''),
            'Family_Friendly':  family_friendly,
            'Kids_Activities':  kids_activities,
            'Attractions':      attractions_val,
            'Accommodation_Type': _safe_get(row, 'Accommodation_Type', 'Hotel & Resort'),
            'Shopping_Items':   _safe_get(row, 'Shopping_Items', 'Local souvenirs'),
            'Image_Query':      image_query,
            'Outbound_Options': outbound_options,
            'Return_Options':   return_options,
            'Budget_Report':    budget_report,
            'Weather':          weather_info
        })

    # Split by budget
    matches      = [d for d in scored if d['Total_Cost'] <= budget]
    alternatives = [d for d in scored if d['Total_Cost'] >  budget]

    # Sort: matches by Score DESC, alternatives by Total_Cost ASC
    matches      = sorted(matches,      key=lambda x: x['Score'], reverse=True)
    alternatives = sorted(alternatives, key=lambda x: x['Total_Cost'])

    # Return all matches; if filtering by a state/destination, include all alternatives in that region
    is_filtered_location = bool(target_state and target_state.lower() not in ['all', 'anywhere in the world'])
    top_matches = matches
    top_alts    = alternatives if is_filtered_location else (alternatives[:3] if not top_matches else [])

    # Enrich top displayed recommendations with live Open-Meteo forecasts (capped to keep latency fast)
    targets_to_enrich = ((top_matches[:5] if top_matches else []) + top_alts)[:5]
    for item in targets_to_enrich:
        try:
            item['Weather'] = get_weather_forecast(
                item['Destination'],
                target_date_str=travel_date,
                best_season=item.get('Weather', {}).get('best_season', 'Winter')
            )
        except Exception:
            pass

    suggestions = build_suggestions(top_alts, budget, days, travelers) if top_alts else []

    return {
        'matches':      top_matches,
        'alternatives': top_alts,
        'suggestions':  suggestions,
        'dynamic_state_info': df.attrs.get('dynamic_state_info') if hasattr(df, 'attrs') else None
    }
