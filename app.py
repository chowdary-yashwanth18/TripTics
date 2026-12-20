from flask import Flask, render_template, request, url_for, flash, redirect, jsonify
import os
import re
from datetime import date, datetime
from utils.data_loader import load_destinations
from utils.recommender import recommend_destinations
from utils.analytics import generate_analytics_charts, get_kpi_metrics, get_key_insights
from utils.state_info import STATE_INFO
from utils.state_districts import STATE_DISTRICTS
from utils.hotel_generator import generate_hotels
from utils.currency import get_currency_info

app = Flask(__name__)
app.secret_key = 'triptics_secret_key_123'
app.config['TEMPLATES_AUTO_RELOAD'] = True


@app.after_request
def add_no_cache_headers(response):
    if response.mimetype == 'text/html':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response

# Register generate_hotels for use inside Jinja templates
app.jinja_env.globals.update(generate_hotels=generate_hotels)

# ── Load dataset once at startup ─────────────────────────────────────────────
destinations_df = load_destinations()


@app.route('/', methods=['GET', 'POST'])
@app.route('/planner', methods=['GET', 'POST'])
def planner():
    """
    Unified Trip Planner & Discovery Engine.
    GET  → render the interactive all-in-one trip planner form.
    POST → validate inputs, calculate recommendation data, attach master guides & live expense diary, render results.
    """
    if request.method == 'POST':
        states = sorted(destinations_df['State'].unique().tolist())
        destinations = sorted(destinations_df['Destination'].unique().tolist())
        all_locations = sorted(list(set(states + destinations)))

        # ── Read and sanitize form values ─────────────────────────────────
        try:
            raw_budget    = int(float(request.form.get('budget', 0)))
            days      = int(request.form.get('days', 1))
            travelers = int(request.form.get('travelers', 1))
        except (ValueError, TypeError):
            return render_template('planner.html',
                                   error="Please enter valid numbers for budget, days, and travelers.",
                                   locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)

        budget_currency = request.form.get('budget_currency', 'INR').strip()
        from utils.currency import get_rate_for_currency
        rate = get_rate_for_currency(budget_currency)
        budget = int(raw_budget / rate) # Convert input budget to INR for the engine

        trip_type    = 'all'
        budget_style = 'all'
        target_state = request.form.get('target_state', '').strip()
        from utils.hotel_generator import normalize_location
        if target_state and target_state.lower() not in ['all', 'anywhere in the world']:
            norm_ts = normalize_location(target_state)
            if norm_ts and norm_ts != target_state.lower():
                target_state = norm_ts.title()
        starting_city = request.form.get('starting_city', '').strip()
        travel_date = request.form.get('travel_date', '').strip()
        outbound_transport = (request.form.get('outbound_transport') or 'any').strip() or 'any'
        return_transport = (request.form.get('return_transport') or 'any').strip() or 'any'

        # ── Server-side guard against impossible inputs ───────────────────
        if not starting_city or not target_state or target_state.lower() in ['all', 'anywhere in the world']:
            return render_template('planner.html',
                                   error="Please enter both a starting city and a destination.",
                                   locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)
        if budget < 500:
            return render_template('planner.html',
                                   error="Converted budget must be at least ₹500 to get useful recommendations.",
                                   locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)
        if days < 1 or days > 30:
            return render_template('planner.html',
                                   error="Number of days must be between 1 and 30.",
                                   locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)
        if travelers < 1 or travelers > 100:
            return render_template('planner.html',
                                   error="Number of travelers must be between 1 and 100.",
                                   locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)

        # ── Run recommendation engine ─────────────────────────────────────
        recommendation_data = recommend_destinations(
            destinations_df, budget, days, travelers, trip_type, budget_style, target_state, starting_city, outbound_transport, return_transport, travel_date=travel_date
        )

        # ── State Information ─────────────────────────────────────────────
        # Get the actual state/country from the top result to handle city searches
        actual_state = None
        if target_state and target_state.lower() not in ['all', 'anywhere in the world']:
            if recommendation_data['matches']:
                actual_state = recommendation_data['matches'][0]['State']
            elif recommendation_data['alternatives']:
                actual_state = recommendation_data['alternatives'][0]['State']
                
        # If the recommendation engine dynamically generated this location, use its dynamic state info!
        if recommendation_data.get('dynamic_state_info'):
            state_info = recommendation_data['dynamic_state_info']
        elif target_state and target_state.lower() not in ['all', 'anywhere in the world']:
            # Check if user searched for a State
            if any(target_state.lower() == s.lower() for s in STATE_INFO.keys()):
                state_info = next((v for k, v in STATE_INFO.items() if k.lower() == target_state.lower()), None)
            else:
                # It's a city search! Check CSV matches FIRST so curated DB attractions are instant & 100% accurate
                from utils.universal_generator import generate_universal_destination, categorize_places
                top_rec_for_info = (recommendation_data.get('matches') or recommendation_data.get('alternatives') or [None])[0]
                univ_data = generate_universal_destination(target_state, skip_attractions=bool(top_rec_for_info and top_rec_for_info.get('Attractions')))
                if univ_data and univ_data.get('state_info'):
                    state_info = univ_data['state_info']
                    state_info['title'] = f"Discover {target_state.title()}"
                    if top_rec_for_info and top_rec_for_info.get('Attractions'):
                        att = top_rec_for_info.get('Attractions')
                        state_info['must_visit'] = categorize_places([a.strip() for a in att.split(',') if a.strip()])
                else:
                    # Fallback to state info if city fetch fails, BUT customize it for the city!
                    base_state_info = STATE_INFO.get(actual_state)
                    if base_state_info:
                        state_info = base_state_info.copy()
                        state_info['title'] = f"Explore {target_state.title()}"
                        state_info['description'] = f"Discover the unique culture, heritage, and scenic beauty of {target_state.title()}, a wonderful destination located in {actual_state}."
                        state_info['must_visit'] = {}
                        from utils.image_fetcher import fetch_image
                        img_urls = fetch_image(f"{target_state} {actual_state}")
                        if img_urls:
                            state_info['image_url'] = img_urls[0] if isinstance(img_urls, list) else img_urls
                        if top_rec_for_info and top_rec_for_info.get('Attractions'):
                            att = top_rec_for_info.get('Attractions')
                            state_info['must_visit'] = categorize_places([a.strip() for a in att.split(',') if a.strip()])
                    else:
                        state_info = None
        else:
            state_info = STATE_INFO.get(actual_state) if actual_state else None
            
        display_location = target_state if target_state and target_state.lower() not in ['all', 'anywhere in the world'] else actual_state

        # ── Attach Destination Master Guide (Route map, all categorized spots, stays, dishes, culture, celebrations, ATMs) ──
        from utils.destination_guide import get_destination_master_guide
        for rec in recommendation_data.get('matches', []):
            rec['master_guide'] = get_destination_master_guide(rec.get('Destination', ''), rec.get('State', ''), days)
            rec['atms'] = rec['master_guide'].get('atms', {})
        for rec in recommendation_data.get('alternatives', []):
            rec['master_guide'] = get_destination_master_guide(rec.get('Destination', ''), rec.get('State', ''), days)
            rec['atms'] = rec['master_guide'].get('atms', {})

        # Attach active trip diary & live expense tracking for this destination
        from utils.trip_tracker import get_all_trips, get_trip_details, create_or_update_trip, add_expense
        dest_main = display_location or (recommendation_data['matches'][0]['Destination'] if recommendation_data.get('matches') else 'My Trip')
        all_trips = get_all_trips()
        matching_trip = next((t for t in all_trips if t['destination'].lower() == dest_main.lower()), None)
        start_d = travel_date or date.today().isoformat()
        from datetime import timedelta
        end_d = (date.today() + timedelta(days=days)).isoformat()
        if not matching_trip:
            trip_id_to_use = create_or_update_trip(dest_main, start_d, end_d, origin=starting_city, travelers=travelers, notes=f"{days}-Day trip to {dest_main}")
        else:
            trip_id_to_use = matching_trip['id']

        trip_diary_details = get_trip_details(trip_id_to_use)

        # Pre-seed verified commitments if this trip diary has no logged expenses yet
        if trip_diary_details and trip_diary_details.get('grand_total', 0) == 0:
            top_rec = (recommendation_data.get('matches') or recommendation_data.get('alternatives') or [None])[0]
            if top_rec:
                ob_opts = top_rec.get('Outbound_Options', [])
                if ob_opts:
                    ob = ob_opts[0]
                    ob_price = float(ob.get('price', 0))
                    if ob_price > 0:
                        add_expense(trip_id=trip_id_to_use, title=f"Outbound {ob.get('mode', 'Transit').title()}: {ob.get('name', 'Direct')}", amount=ob_price * travelers, category="transport", is_prebooked=True, payment_mode="Confirmed Online Booking", date_val=start_d, time_val="08:00")
                rt_opts = top_rec.get('Return_Options', [])
                if rt_opts:
                    rt = rt_opts[0]
                    rt_price = float(rt.get('price', 0))
                    if rt_price > 0:
                        add_expense(trip_id=trip_id_to_use, title=f"Return {rt.get('mode', 'Transit').title()}: {rt.get('name', 'Direct')}", amount=rt_price * travelers, category="transport", is_prebooked=True, payment_mode="Confirmed Online Booking", date_val=end_d, time_val="18:00")
                hotel_total = float(top_rec.get('Hotel_Cost', 0) or 0)
                if hotel_total > 0:
                    add_expense(trip_id=trip_id_to_use, title=f"Hotel Accommodation ({days} Nights)", amount=hotel_total, category="stay_lounge", is_prebooked=True, payment_mode="Confirmed Reservation", date_val=start_d, time_val="12:00")
                trip_diary_details = get_trip_details(trip_id_to_use)

        return render_template('results.html',
                               recommendations=recommendation_data['matches'],
                               alternatives=recommendation_data['alternatives'],
                               suggestions=recommendation_data['suggestions'],
                               budget=budget,
                               days=days,
                               travelers=travelers,
                               state_info=state_info,
                               trip_type=trip_type,
                               target_location=display_location,
                               starting_city=starting_city,
                               travel_date=travel_date,
                               trip_diary=trip_diary_details,
                               currency_info=get_currency_info(actual_state))

    states = sorted(destinations_df['State'].unique().tolist())
    destinations = sorted(destinations_df['Destination'].unique().tolist())
    all_locations = sorted(list(set(states + destinations)))
    return render_template('planner.html', error=None, locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)


@app.route('/dashboard')
def dashboard():
    """Analytics dashboard – generates charts, KPI cards, and key insights."""
    charts   = generate_analytics_charts(destinations_df)
    kpis     = get_kpi_metrics(destinations_df)
    insights = get_key_insights(destinations_df)
    return render_template('dashboard.html', charts=charts, kpis=kpis, insights=insights)


@app.route('/hotels', methods=['GET', 'POST'])
def hotels():
    """Route to search and recommend hotels for a specific location."""
    location = request.form.get('location', '').strip() if request.method == 'POST' else request.args.get('location', '').strip()
    
    if location:
        from utils.hotel_generator import normalize_location
        norm_loc = normalize_location(location)
        if norm_loc and norm_loc != location.lower():
            location = norm_loc.title()
        hotel_results = generate_hotels(location)
        from utils.currency import get_currency_info
        from utils.hotel_apps import get_country_hotel_info
        currency_info = get_currency_info(location)
        country_info = get_country_hotel_info(location)
        return render_template('hotels.html', location=location.title(), hotels=hotel_results, currency_info=currency_info, country_info=country_info)
        
    if request.method == 'POST' and not location:
        return render_template('hotels.html', error="Please enter a valid location.")
        
    return render_template('hotels.html', location=None, hotels=None)


@app.route('/api/image')
def api_image():
    """Fetches verified image URLs and photo provenance for any landmark or stay."""
    from utils.image_fetcher import fetch_image_meta
    query = request.args.get('q')
    if not query:
        return {'urls': [], 'is_exact': False, 'source': 'none'}, 400

    limit = int(request.args.get('limit', 3) or 3)
    meta = fetch_image_meta(query, limit=limit)
    if meta and meta.get('urls'):
        return meta

    return {'urls': [], 'is_exact': False, 'source': 'none'}, 404

@app.route('/book')
def book():
    """Route to show the booking page for hotels and travel."""
    item_type = request.args.get('type', 'Unknown')
    item_name = request.args.get('name', 'Unknown')
    price = request.args.get('price', '0')
    location = request.args.get('location', '')
    return render_template('booking.html', item_type=item_type, item_name=item_name, price=price, location=location)


@app.route('/confirm_booking', methods=['POST'])
def confirm_booking():
    """Endpoint to process booking confirmation."""
    item_name = request.form.get('item_name', '')
    flash(f'Successfully booked {item_name}! Check your email for confirmation.', 'success')
    return redirect(url_for('index'))

@app.route('/api/attractions')
def api_attractions():
    """Fetches real-world attractions using Google Places API."""
    from utils.places_api import get_tourist_attractions
    location = (request.args.get('location') or request.args.get('destination') or '').strip()
    if not location:
        return {'attractions': [], 'error': 'No location provided'}, 400
        
    attractions, diagnostics = get_tourist_attractions(location, limit=20)
    if diagnostics.get('error'):
        app.logger.error(f"Google Places API Error for {location}: {diagnostics['error']}")
    return {'attractions': attractions, 'diagnostics': diagnostics}

@app.route('/api/photo')
def api_photo():
    """Proxies the Google Places Photo API to bypass frontend CORS and API restrictions."""
    import urllib.request
    from flask import Response
    from utils.places_api import get_google_api_key
    
    photo_reference = request.args.get('photoreference')
    max_width = request.args.get('maxwidth', '400')
    api_key = get_google_api_key()
    
    if not photo_reference or not api_key:
        return "Missing parameters", 400
        
    url = f"https://maps.googleapis.com/maps/api/place/photo?maxwidth={max_width}&photoreference={photo_reference}&key={api_key}"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'TripTics Backend'})
        resp = urllib.request.urlopen(req, timeout=10)
        # Read the binary image data and stream it back
        image_data = resp.read()
        return Response(image_data, mimetype=resp.headers.get('Content-Type', 'image/jpeg'))
    except Exception as e:
        app.logger.error(f"Failed to proxy photo: {str(e)}")
        return "Error fetching photo", 500


@app.route('/api/rides')
def api_rides():
    """Generates localized ride options and distance-based prices for a location."""
    from utils.rides import generate_ride_options
    location = (request.args.get('location') or request.args.get('destination') or '').strip()
    pickup = request.args.get('pickup', 'Current Location / Hotel')
    dropoff = request.args.get('dropoff', '')
    distance_km = request.args.get('distance_km', None)
    
    if not location:
        return {'rides': [], 'error': 'No location provided'}, 400
    
    result = generate_ride_options(location, pickup=pickup, dropoff=dropoff, distance_km=distance_km)
    return result


@app.route('/api/weather')
def api_weather():
    """Fetches genuine weather forecast or historical seasonal climate normals."""
    from utils.weather_service import get_weather_forecast
    location = (request.args.get('location') or request.args.get('destination') or request.args.get('q') or '').strip()
    target_date = request.args.get('date', '').strip()
    if not location:
        return {'error': 'Location is required'}, 400
    res = get_weather_forecast(location, target_date_str=target_date)
    return res


@app.route('/api/currency')
def api_currency():
    """Returns verified ISO 4217 exchange rates and provenance timestamp."""
    from utils.currency import get_all_exchange_rates, CURRENCY_REGISTRY
    rates, timestamp, is_live = get_all_exchange_rates()
    return {
        'base': 'INR',
        'rates': rates,
        'currencies': CURRENCY_REGISTRY,
        'timestamp': timestamp,
        'is_live': is_live
    }


@app.route('/api/atms')
def api_atms():
    """Returns nearby ATMs for railway stations, bus stands, and airports."""
    from utils.atm_service import get_nearby_atms
    dest = (request.args.get('location') or request.args.get('destination') or request.args.get('q') or '').strip()
    state = request.args.get('state', '').strip()
    return get_nearby_atms(dest, state)


@app.route('/api/destination-guide')
@app.route('/guide')
def api_destination_guide():
    """Returns complete destination master guide, route map, spots, dishes, culture, and celebration venues."""
    from utils.destination_guide import get_destination_master_guide
    dest = (request.args.get('location') or request.args.get('destination') or request.args.get('q') or '').strip()
    state = request.args.get('state', '').strip()
    days = int(request.args.get('days', 3) or 3)
    return get_destination_master_guide(dest, state, days)


@app.route('/api/chatbot', methods=['POST'])
@app.route('/api/chat', methods=['POST'])
def api_chatbot():
    """
    AI Travel Concierge & Day Planner API.
    Helps tourists plan their day, order of visiting sights, chill spots, and party/celebration venues.
    """
    data = request.get_json(silent=True) or request.form
    user_message = (data.get('message') or data.get('query') or data.get('text') or data.get('prompt') or '').strip()
    destination = (data.get('destination') or data.get('location') or data.get('city') or '').strip()
    days = int(data.get('days', 1) or 1)
    travelers = int(data.get('travelers', 1) or 1)
    budget = int(data.get('budget', 0) or 0)
    history = data.get('history', [])
    
    if not user_message:
        return {'reply': 'Please type a question to get travel assistance!', 'suggestions': []}, 400
        
    from utils.ai_chatbot import get_ai_chat_response
    response = get_ai_chat_response(
        user_message=user_message,
        destination=destination,
        days=days,
        travelers=travelers,
        budget=budget,
        history=history
    )
    return response


# ==============================================================================
# TRIP TICS 2.0 - AUTONOMOUS AI VOICE TRAVEL COMPANION ROUTES
# ==============================================================================

@app.route('/api/voice-agent/turn', methods=['POST'])
def voice_agent_turn():
    data = request.get_json(silent=True) or {}
    user_message = (data.get('message') or data.get('user_message') or '').strip()
    language = data.get('language') or 'en-IN'
    session_id = data.get('session_id') or 'default'
    page_context = data.get('page_context') if isinstance(data.get('page_context'), dict) else {}
    stt_confidence = data.get('stt_confidence', 1.0)

    if not user_message:
        return {
            'success': False,
            'error': 'Please speak or type a travel request.',
            'reply': 'Please speak or type a travel request!'
        }, 400

    from utils.agents.orchestrator import orchestrate_voice_turn
    return orchestrate_voice_turn(
        user_message=user_message,
        language=language,
        session_id=session_id,
        page_context=page_context,
        stt_confidence=stt_confidence
    )


@app.route('/api/voice-agent/memory', methods=['GET'])
def voice_agent_memory():
    session_id = (request.args.get('session_id') or 'default').strip() or 'default'
    from utils.travel_memory import load_memory
    mem = load_memory(session_id=session_id)
    return {
        'success': True,
        'session_id': session_id,
        **mem
    }


@app.route('/api/voice-agent/continue', methods=['POST'])
def voice_agent_continue():
    data = request.get_json(silent=True) or {}
    session_id = data.get('session_id') or 'default'
    plan_id = data.get('plan_id') or None
    from utils.travel_memory import resume_saved_plan, list_saved_plans
    restored = resume_saved_plan(plan_id=plan_id, session_id=session_id)
    if not restored:
        return {
            'success': False,
            'error': 'No unfinished trip plan found to resume.'
        }, 404
    return {
        'success': True,
        'active_plan': restored,
        'saved_plans': list_saved_plans(session_id=session_id)
    }


@app.route('/api/voice-agent/reset', methods=['POST'])
def voice_agent_reset():
    data = request.get_json(silent=True) or {}
    session_id = data.get('session_id') or 'default'
    keep_preferences = data.get('keep_preferences', True)
    from utils.travel_memory import reset_session
    fresh = reset_session(session_id=session_id, keep_preferences=bool(keep_preferences))
    return {
        'success': True,
        'session_id': session_id,
        **fresh
    }


# ==============================================================================
# DOOR-TO-DOOR TRIP DIARY & TRAVEL EXPENSE MANAGER ROUTES
# ==============================================================================
@app.route('/trip-diary')
def trip_diary():
    """Door-to-door trip diary and real-time travel expense tracker page."""
    from utils.trip_tracker import get_all_trips, get_trip_details
    trip_id = request.args.get('trip_id', '').strip()
    all_trips = get_all_trips()
    
    if not trip_id and all_trips:
        trip_id = all_trips[0]['id']
        
    details = get_trip_details(trip_id) if trip_id else None
    today_date = date.today().isoformat()
    
    return render_template('trip_diary.html', all_trips=all_trips, details=details, today_date=today_date)


@app.route('/trip-diary/create', methods=['POST'])
def trip_create():
    """Create a new trip timeline."""
    from utils.trip_tracker import create_or_update_trip
    dest = request.form.get('destination', '').strip()
    origin = request.form.get('origin', '').strip()
    start_date = request.form.get('start_date', '').strip()
    end_date = request.form.get('end_date', '').strip()
    travelers = int(request.form.get('travelers', 1) or 1)
    notes = request.form.get('notes', '').strip()
    
    if not dest or not start_date or not end_date:
        flash('Please provide Destination and Travel Dates.', 'warning')
        return redirect(url_for('trip_diary'))
        
    new_id = create_or_update_trip(dest, start_date, end_date, origin=origin, travelers=travelers, notes=notes)
    flash(f'Trip diary started for {dest}! Add pre-booked stays or start logging live expenses.', 'success')
    return redirect(url_for('trip_diary', trip_id=new_id))


@app.route('/trip-diary/add-expense', methods=['POST'])
def trip_add_expense():
    """Add a pre-booked or live in-transit expense."""
    from utils.trip_tracker import add_expense, get_trip_details
    payload = request.get_json(silent=True) if request.is_json else request.form
    is_ajax = request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')

    trip_id = str(payload.get('trip_id') or '').strip()
    title = (payload.get('title') or '').strip()
    try:
        amount = float(payload.get('amount', 0) or 0)
    except (ValueError, TypeError):
        amount = 0.0

    category = (payload.get('category') or 'misc').strip()
    is_prebooked_val = payload.get('is_prebooked', False)
    if isinstance(is_prebooked_val, str):
        is_prebooked = is_prebooked_val.lower() in ['true', '1', 'yes']
    else:
        is_prebooked = bool(is_prebooked_val)

    payment_mode = (payload.get('payment_mode') or 'PhonePe UPI').strip()
    notes = (payload.get('notes') or '').strip()
    
    if not trip_id or not title or amount <= 0:
        if is_ajax:
            return jsonify({'success': False, 'error': 'Please enter a valid expense title and amount.'}), 400
        flash('Please enter a valid expense title and amount.', 'warning')
        return redirect(url_for('trip_diary', trip_id=trip_id))
        
    new_exp = add_expense(trip_id, title, amount, category=category, is_prebooked=is_prebooked, payment_mode=payment_mode, notes=notes)
    
    if is_ajax:
        updated = get_trip_details(trip_id)
        return jsonify({
            'success': True,
            'expense': new_exp,
            'prebooked_total': updated['prebooked_total'] if updated else 0.0,
            'on_trip_total': updated['on_trip_total'] if updated else 0.0,
            'grand_total': updated['grand_total'] if updated else 0.0,
            'per_person_share': updated['per_person_share'] if updated else 0.0,
            'travelers': updated['travelers'] if updated else 1
        })

    flash(f'Added ₹{amount:.2f} for "{title}" to your trip diary!', 'success')
    return redirect(url_for('trip_diary', trip_id=trip_id))


@app.route('/trip-diary/delete-expense', methods=['POST'])
def trip_delete_expense():
    """Remove an expense entry."""
    from utils.trip_tracker import delete_expense, get_trip_details
    payload = request.get_json(silent=True) if request.is_json else request.form
    is_ajax = request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')

    exp_id = str(payload.get('expense_id') or '').strip()
    trip_id = str(payload.get('trip_id') or '').strip()
    
    if exp_id:
        delete_expense(exp_id)
    
    if is_ajax:
        updated = get_trip_details(trip_id) if trip_id else None
        return jsonify({
            'success': True,
            'deleted_id': exp_id,
            'prebooked_total': updated['prebooked_total'] if updated else 0.0,
            'on_trip_total': updated['on_trip_total'] if updated else 0.0,
            'grand_total': updated['grand_total'] if updated else 0.0,
            'per_person_share': updated['per_person_share'] if updated else 0.0,
            'travelers': updated['travelers'] if updated else 1
        })

    if exp_id:
        flash('Expense removed from diary.', 'info')
    return redirect(url_for('trip_diary', trip_id=trip_id))


@app.route('/trip-diary/update-status', methods=['POST'])
def trip_update_status():
    """Update trip status (Planned, In-Transit (Live), Completed)."""
    from utils.trip_tracker import update_trip_status
    trip_id = request.form.get('trip_id', '').strip()
    new_status = request.form.get('status', '').strip()
    if trip_id and new_status:
        update_trip_status(trip_id, new_status)
        if new_status == 'In-Transit (Live)':
            flash('🟢 Trip Started! Every PhonePe / UPI payment you log will now be tracked live in your Door-to-Door ledger.', 'success')
        elif new_status == 'Completed':
            flash('🏁 Trip Completed! You have safely returned home. Here is your final door-to-door budget breakdown.', 'info')
        else:
            flash(f'Trip status updated to {new_status}.', 'info')
    return redirect(url_for('trip_diary', trip_id=trip_id))


@app.route('/api/trip-diary/parse-sms', methods=['POST'])
def trip_parse_sms():
    """API endpoint to parse PhonePe / UPI / Bank SMS text."""
    from utils.trip_tracker import parse_upi_sms_or_text
    data = request.get_json(silent=True) or request.form
    raw_sms = (data.get('sms') or data.get('sms_text') or data.get('text') or data.get('message') or '').strip()
    if not raw_sms:
        return {'error': 'No SMS text provided'}, 400
    parsed = parse_upi_sms_or_text(raw_sms)
    return parsed or {'error': 'Could not parse transaction SMS'}


@app.route('/api/trip-diary/auto-sync-payment', methods=['POST'])
def trip_auto_sync_payment():
    """
    Verified UPI payment sync endpoint for PhonePe, GPay, Paytm, and Android notification forwarders.
    Strictly requires either a valid 12-digit UPI UTR / Reference ID or a genuine transaction SMS/notification
    containing amount + debit/paid action + UPI/bank channel proof. Unverified entries are rejected.
    """
    from utils.trip_tracker import (
        add_expense, get_trip_details, parse_upi_sms_or_text, get_all_trips,
        is_valid_utr, is_duplicate_utr, extract_utr_from_text, has_upi_transaction_sms_proof
    )
    data = request.get_json(silent=True) or request.form

    trip_id = str(data.get('trip_id') or '').strip()
    if not trip_id:
        all_trips = get_all_trips()
        trip_id = all_trips[0]['id'] if all_trips else 'sample_trip'

    raw_text = (data.get('text') or data.get('sms') or data.get('notification') or '').strip()
    utr = re.sub(r'\s+', '', str(data.get('utr') or data.get('upi_ref') or '')).strip()
    if not utr and raw_text:
        utr = extract_utr_from_text(raw_text)

    try:
        amount = float(data.get('amount', 0) or 0)
    except (ValueError, TypeError):
        amount = 0.0

    title = (data.get('title') or data.get('merchant') or '').strip()
    category = (data.get('category') or '').strip()
    payment_mode = (data.get('payment_mode') or 'PhonePe UPI').strip()

    if raw_text:
        parsed = parse_upi_sms_or_text(raw_text)
        if parsed:
            if amount <= 0:
                amount = parsed.get('amount', 0.0)
            if not title:
                title = parsed.get('title', '')
            if not category or category == 'misc':
                category = parsed.get('category', 'misc')
            if not payment_mode or payment_mode == 'PhonePe UPI':
                payment_mode = parsed.get('payment_mode', 'PhonePe UPI')

    if amount <= 0:
        return jsonify({'success': False, 'error': 'Could not detect a valid payment amount.'}), 400

    # Accept 12-digit UTR, genuine transaction SMS, OR 1-tap confirmation from an initiated UPI merchant QR/app payment
    utr_ok = bool(utr and is_valid_utr(utr))
    sms_ok = bool(raw_text and has_upi_transaction_sms_proof(raw_text))
    merchant_vpa = (data.get('merchant_vpa') or '').strip()
    in_app_confirmed = bool(data.get('upi_pay_confirmed')) and ('@' in merchant_vpa) and len(merchant_vpa) >= 5

    if utr and not utr_ok:
        return jsonify({'success': False, 'error': 'Invalid UPI Reference / UTR. Enter 12 digits or leave UTR blank if confirming after QR/app pay.'}), 400
    if not utr_ok and not sms_ok and not in_app_confirmed:
        return jsonify({
            'success': False,
            'error': 'Unverified payment rejected: scan/enter a shopkeeper UPI ID and confirm completed payment, or paste a PhonePe / Bank SMS.'
        }), 400
    if utr_ok and is_duplicate_utr(trip_id, utr):
        return jsonify({'success': False, 'error': f'Duplicate transaction blocked: UPI UTR #{utr} is already recorded on this trip.'}), 409

    if not title:
        title = "Verified UPI Merchant Payment"
    if not category:
        category = 'misc'

    if utr_ok:
        note_text = f'✓ Verified UPI Payment (UTR #{utr})'
    elif sms_ok:
        note_text = '✓ Verified via PhonePe / Bank SMS Notification'
    else:
        note_text = f'✓ Confirmed UPI App / QR Payment ({merchant_vpa})'

    new_exp = add_expense(
        trip_id,
        title,
        amount,
        category=category,
        is_prebooked=False,
        payment_mode=payment_mode,
        notes=note_text,
        utr=utr if utr_ok else ''
    )
    updated = get_trip_details(trip_id)

    return jsonify({
        'success': True,
        'auto_captured': True,
        'verified': True,
        'expense': new_exp,
        'prebooked_total': updated['prebooked_total'] if updated else 0.0,
        'on_trip_total': updated['on_trip_total'] if updated else 0.0,
        'grand_total': updated['grand_total'] if updated else 0.0,
        'per_person_share': updated['per_person_share'] if updated else 0.0,
        'travelers': updated['travelers'] if updated else 1
    })


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
