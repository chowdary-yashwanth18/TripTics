from flask import Flask, render_template, request, url_for, flash, redirect, jsonify, session
from functools import wraps
import json
import os
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlparse
from utils.data_loader import load_destinations
from utils.recommender import recommend_destinations
from utils.analytics import generate_analytics_charts, get_kpi_metrics, get_key_insights
from utils.state_info import STATE_INFO
from utils.state_districts import STATE_DISTRICTS
from utils.hotel_generator import generate_hotels
from utils.currency import get_currency_info
from utils.auth_store import (
    init_auth_db,
    register_user,
    authenticate_user,
    get_user_by_id,
    create_password_reset,
    verify_password_reset_otp,
    revoke_password_reset,
    complete_password_reset,
    update_user_profile_or_password,
    list_all_users,
    list_recent_audit_logs,
    admin_set_user_role,
    admin_toggle_user_status,
    log_auth_event,
    create_phone_otp,
    verify_phone_otp,
)
from utils.email_service import get_email_gateway_status, send_password_reset_otp_email
from utils.sms_service import get_sms_gateway_status

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY') or os.urandom(32).hex()
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.permanent_session_lifetime = timedelta(days=14)
app.config['TEMPLATES_AUTO_RELOAD'] = True
init_auth_db()


@app.after_request
def add_no_cache_headers(response):
    if response.mimetype == 'text/html':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response

# Register generate_hotels for use inside Jinja templates
app.jinja_env.globals.update(generate_hotels=generate_hotels)


def _current_session_user():
    uid = session.get('user_id')
    if not uid:
        return None
    u = get_user_by_id(uid)
    if not u or not int(u.get('is_active', 1)):
        session.pop('user_id', None)
        session.pop('user_role', None)
        return None
    return u


@app.context_processor
def inject_current_user():
    from utils.speech_services import read_env_secret
    return {
        'current_user': _current_session_user(),
        'enable_external_nova': read_env_secret('ENABLE_EXTERNAL_NOVA', '0') == '1',
    }


def _is_safe_next_url(target):
    if not target or not isinstance(target, str):
        return False
    parsed = urlparse(target)
    return (not parsed.scheme) and (not parsed.netloc) and target.startswith('/') and (not target.startswith('//'))


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _current_session_user()
        if not user:
            flash('Please sign in to access your TripTics account.', 'info')
            return redirect(url_for('login', next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _current_session_user()
        if not user:
            flash('Admin credentials required. Sign in through the Admin Console.', 'warning')
            return redirect(url_for('login', tab='admin', next=request.path))
        if user.get('role') != 'admin':
            return render_template('admin_forbidden.html', user=user), 403
        return fn(*args, **kwargs)
    return wrapper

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
        from utils.location_autocomplete import resolve_canonical_place
        if target_state and target_state.lower() not in ['all', 'anywhere in the world']:
            norm_ts = normalize_location(target_state)
            if norm_ts and norm_ts != target_state.lower():
                target_state = norm_ts.title()
            target_state = resolve_canonical_place(target_state) or target_state
        starting_city = request.form.get('starting_city', '').strip()
        if starting_city:
            starting_city = resolve_canonical_place(starting_city) or starting_city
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
                        from utils.image_fetcher import fetch_image_meta
                        img_meta = fetch_image_meta(f"{target_state} {actual_state}", limit=1, allow_network=True)
                        state_info['image_url'] = img_meta['urls'][0] if img_meta and img_meta.get('is_exact') and img_meta.get('urls') else ""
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
        from utils.trip_tracker import get_all_trips, get_trip_details, create_or_update_trip, add_expense, update_trip_budget
        dest_main = display_location or (recommendation_data['matches'][0]['Destination'] if recommendation_data.get('matches') else 'My Trip')
        all_trips = get_all_trips()
        matching_trip = next((t for t in all_trips if t['destination'].lower() == dest_main.lower()), None)
        start_d = travel_date or date.today().isoformat()
        from datetime import timedelta
        end_d = (date.today() + timedelta(days=days)).isoformat()
        if not matching_trip:
            trip_id_to_use = create_or_update_trip(dest_main, start_d, end_d, origin=starting_city, travelers=travelers, notes=f"{days}-Day trip to {dest_main}", budget=budget)
        else:
            trip_id_to_use = matching_trip['id']
            if not matching_trip.get('budget') and budget:
                update_trip_budget(trip_id_to_use, budget)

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

        struct_itin = _build_results_structured_itinerary(display_location, days, travelers, budget, actual_state)
        stay_query = (display_location or (struct_itin.get('destination') if struct_itin else '') or '').strip()
        rec_hotels, stay_rooms, stay_nights = _get_results_smart_stays(stay_query, travelers, days, budget)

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
                               currency_info=get_currency_info(actual_state),
                               structured_itinerary=struct_itin,
                               recommended_hotels=rec_hotels,
                               hotel_rooms_needed=stay_rooms,
                               hotel_nights=stay_nights)

    states = sorted(destinations_df['State'].unique().tolist())
    destinations = sorted(destinations_df['Destination'].unique().tolist())
    all_locations = sorted(list(set(states + destinations)))
    return render_template('planner.html', error=None, locations=all_locations, states_list=states, state_districts=STATE_DISTRICTS)


def _build_results_structured_itinerary(destination, days, travelers, budget, state=''):
    try:
        from utils.agents.tool_registry import build_structured_itinerary
        return build_structured_itinerary(destination, days, travelers, budget, state=state or '')
    except Exception:
        return None


def _get_results_smart_stays(destination, travelers, days, budget):
    try:
        from utils.agents.tool_registry import _compute_hotel_recommendations
        return _compute_hotel_recommendations(
            destination,
            mode='best_value',
            guests=travelers or 2,
            days=days or 3,
            budget=budget or 20000,
        )
    except Exception:
        return [], 1, max(1, int(days or 3) - 1)


@app.route('/results', methods=['GET', 'POST'])
def results_page():
    """Compatible alias route rendering itinerary results from POST, query args, or active session plan."""
    if request.method == 'POST':
        return planner()
    dest = (request.args.get('destination') or request.args.get('target_state') or '').strip()
    start = (request.args.get('starting_city') or 'Visakhapatnam').strip()
    days = int(request.args.get('days') or 3)
    travelers = int(request.args.get('travelers') or 2)
    budget = int(request.args.get('budget') or 20000)
    if not dest:
        from utils.travel_memory import get_active_plan
        ap = get_active_plan(session_id=_scoped_voice_session_id('default'))
        if ap and ap.get('destination'):
            dest = ap['destination']
            start = ap.get('starting_city') or start
            days = int(ap.get('days') or days)
            travelers = int(ap.get('travelers') or travelers)
            budget = int(ap.get('budget') or budget)
    if not dest:
        return redirect(url_for('planner'))
    # Evaluate planner flow programmatically with merged parameters
    with app.test_request_context('/planner', method='POST', data={
        'starting_city': start,
        'target_state': dest,
        'days': str(days),
        'travelers': str(travelers),
        'budget': str(budget),
        'budget_currency': 'INR',
    }):
        return planner()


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


@app.route('/api/locations/autocomplete')
def api_locations_autocomplete():
    """Debounced location autocomplete returning grounded cities, districts, states, and attractions."""
    from utils.location_autocomplete import search_locations
    q = (request.args.get('q') or request.args.get('query') or '').strip()
    kind = (request.args.get('kind') or 'all').strip()
    try:
        limit = int(request.args.get('limit') or 10)
    except (TypeError, ValueError):
        limit = 10
    if not q:
        return jsonify({'success': True, 'query': '', 'results': []})
    matches = search_locations(q, kind=kind, limit=limit)
    return jsonify({'success': True, 'query': q, 'results': matches})


@app.route('/api/rides')
def api_rides():
    """Intelligent Ride & Cab Comparison API supporting 3 pricing states, provider registry & capacity filtering."""
    from utils.rides import generate_ride_options
    from services.live_ride_service import RideSearchService

    location = (request.args.get('location') or request.args.get('destination') or '').strip()
    pickup = request.args.get('pickup', 'Current Location / Hotel')
    dropoff = request.args.get('dropoff', '')
    distance_km = request.args.get('distance_km', None)
    try:
        passengers = int(request.args.get('passengers') or 2)
    except (TypeError, ValueError):
        passengers = 2
    try:
        luggage = int(request.args.get('luggage') or 1)
    except (TypeError, ValueError):
        luggage = 1
    vehicle_type = (request.args.get('vehicle_type') or '').strip().lower()
    budget_pref = (request.args.get('budget_preference') or 'lowest_price').strip().lower()
    sort_by = (request.args.get('sort_by') or 'lowest_price').strip().lower()
    time_of_day = (request.args.get('time_of_day') or 'day').strip().lower()
    if time_of_day not in ('day', 'night'):
        time_of_day = 'day'
    prov_raw = (request.args.get('providers') or '').strip()
    providers = [p.strip() for p in prov_raw.split(',') if p.strip()] if prov_raw else None

    if not location and not (pickup and dropoff):
        return {'rides': [], 'options': [], 'error': 'No location provided'}, 400

    base_res = generate_ride_options(
        location or 'India',
        pickup=pickup,
        dropoff=dropoff,
        distance_km=distance_km,
        time_of_day=time_of_day,
    )
    search_res = RideSearchService().search_and_compare(
        pickup=pickup,
        dropoff=dropoff,
        city=location,
        passengers=passengers,
        luggage=luggage,
        providers=providers,
        vehicle_type=vehicle_type,
        sort_by=sort_by,
        allow_browser=False,
        time_of_day=time_of_day,
    )
    comp = search_res['legacy_comparison']
    base_res['comparison'] = comp
    base_res['options'] = comp['options']
    base_res['recommendation_label'] = comp['recommendation_label']
    base_res['potential_savings_inr'] = comp['potential_savings_inr']
    base_res['excluded_reasons'] = comp['excluded_reasons']
    base_res['provider_registry'] = search_res['provider_registry']
    base_res['verified_options'] = search_res['verified_options']
    base_res['unavailable_providers'] = search_res['unavailable_providers']
    base_res['estimated_alternatives'] = search_res['estimated_alternatives']
    base_res['verdict_scope'] = search_res['verdict_scope']
    base_res['retrieved_at'] = search_res['retrieved_at']
    base_res['tariff_city'] = comp.get('tariff_city')
    base_res['is_exact_city_tariff'] = comp.get('is_exact_city_tariff')
    base_res['tariff_source'] = comp.get('tariff_source')
    base_res['tariff_last_updated'] = comp.get('tariff_last_updated')
    base_res['time_of_day'] = comp.get('time_of_day', time_of_day)
    return base_res


@app.route('/travel/cabs')
@app.route('/rides')
def travel_cabs_page():
    """Dedicated Intelligent Low-Cost Cab & Local Transport Comparison workspace."""
    from services.live_ride_service import RideSearchService
    from utils.rides import get_realistic_default_route
    from utils.trip_tracker import get_all_trips
    location = (request.args.get('location') or 'Visakhapatnam').strip()
    def_pk, def_dp = get_realistic_default_route(location)
    pickup = (request.args.get('pickup') or def_pk).strip()
    dropoff = (request.args.get('dropoff') or def_dp).strip()
    try:
        passengers = max(1, min(50, int(request.args.get('passengers') or 2)))
    except (TypeError, ValueError):
        passengers = 2
    try:
        luggage = max(0, min(30, int(request.args.get('luggage') or 1)))
    except (TypeError, ValueError):
        luggage = 1
    vehicle_type = (request.args.get('vehicle_type') or '').strip().lower()
    sort_by = (request.args.get('sort_by') or 'lowest_price').strip().lower()
    time_of_day = (request.args.get('time_of_day') or 'day').strip().lower()
    if time_of_day not in ('day', 'night'):
        time_of_day = 'day'

    svc = RideSearchService(enable_grounding=True)
    search_res = svc.search_and_compare(
        pickup=pickup,
        dropoff=dropoff,
        city=location,
        passengers=passengers,
        luggage=luggage,
        vehicle_type=vehicle_type,
        sort_by=sort_by,
        allow_browser=False,
        time_of_day=time_of_day,
    )
    comp = search_res['legacy_comparison']
    comp['provider_registry'] = search_res['provider_registry']
    comp['verdict_scope'] = search_res['verdict_scope']
    comp['retrieved_at'] = search_res['retrieved_at']
    comp['verified_options'] = search_res['verified_options']
    comp['unavailable_providers'] = search_res['unavailable_providers']
    comp['google_grounding_benchmark'] = search_res.get('google_grounding_benchmark')
    all_trips = get_all_trips()
    active_trip = next((t for t in reversed(all_trips) if location.lower() in (t.get('destination') or '').lower()), all_trips[-1] if all_trips else None)
    return render_template('cabs.html', comparison=comp, sort_by=sort_by, vehicle_type=vehicle_type, time_of_day=time_of_day, active_trip=active_trip)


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

def _scoped_voice_session_id(raw_sid):
    """Prevents cross-user trip/conversation leakage when authenticated."""
    sid = re.sub(r"[^a-zA-Z0-9_\-:.]", "", str(raw_sid or "default").strip()) or "default"
    cur_u = _current_session_user()
    if cur_u:
        return f"u{cur_u['id']}_{sid}"
    return sid


@app.route('/api/voice-agent/capabilities', methods=['GET'])
def voice_agent_capabilities():
    from utils.speech_services import get_speech_and_ai_capabilities
    return jsonify({'success': True, **get_speech_and_ai_capabilities()})


@app.route('/api/voice-agent/stt', methods=['POST'])
def voice_agent_stt():
    from utils.speech_services import transcribe_audio_groq
    lang = request.form.get('language') or (request.get_json(silent=True) or {}).get('language') or 'en-IN'
    fobj = request.files.get('audio')
    if fobj:
        audio_bytes = fobj.read()
        fname = fobj.filename or 'speech.webm'
    else:
        payload = request.get_json(silent=True) or {}
        b64 = payload.get('audio_base64') or ''
        fname = payload.get('filename') or 'speech.webm'
        if b64:
            import base64
            try:
                audio_bytes = base64.b64decode(b64.split(',')[-1])
            except Exception:
                audio_bytes = b''
        else:
            audio_bytes = b''
    res = transcribe_audio_groq(audio_bytes, filename=fname, language=lang)
    return jsonify(res), 200


@app.route('/api/voice-agent/tts', methods=['POST'])
def voice_agent_tts():
    from flask import Response
    from utils.speech_services import synthesize_speech_edge_tts, synthesize_speech_elevenlabs
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    lang = data.get('language') or 'en-IN'
    audio_bytes, meta = synthesize_speech_elevenlabs(text, language=lang)
    if audio_bytes:
        return Response(audio_bytes, mimetype='audio/mpeg', headers={'X-TTS-Provider': 'elevenlabs', 'Cache-Control': 'no-store'})
    audio_bytes, meta = synthesize_speech_edge_tts(text, language=lang)
    if audio_bytes:
        return Response(audio_bytes, mimetype='audio/mpeg', headers={'X-TTS-Provider': 'edge-tts', 'Cache-Control': 'no-store'})
    return jsonify({'success': False, **meta}), 200


@app.after_request
def _disable_stale_html_cache(response):
    if request.endpoint in ('planner', 'results_page', 'hotels', 'travel_cabs_page', 'trip_diary', 'dashboard'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
    return response


@app.route('/api/voice-agent/tools', methods=['GET'])
def voice_agent_tools():
    from utils.agents.tool_registry import TOOL_SCHEMAS
    return jsonify({'success': True, 'tools': list(TOOL_SCHEMAS.keys()), 'schemas': TOOL_SCHEMAS})


@app.route('/api/voice-agent/execute-tool', methods=['POST'])
def voice_agent_execute_tool():
    from utils.agents.tool_registry import execute_registered_tool
    data = request.get_json(silent=True) or {}
    tool_name = (data.get('tool') or '').strip()
    args = data.get('args') or {}
    raw_sid = data.get('session_id') or 'default'
    res = execute_registered_tool(tool_name, args, session_id=_scoped_voice_session_id(raw_sid))
    status = 200 if res.get('success') else 400
    return jsonify(res), status


@app.route('/api/itinerary/update-attractions', methods=['POST'])
def api_itinerary_update_attractions():
    from utils.agents.tool_registry import build_structured_itinerary
    data = request.get_json(silent=True) or {}
    dest = (data.get('destination') or '').strip()
    if not dest:
        return jsonify({'success': False, 'error': 'Destination required'}), 400
    try:
        days = int(data.get('days') or 3)
        travelers = int(data.get('travelers') or 2)
        budget = int(data.get('budget') or 20000)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid numeric fields'}), 400
    selected = data.get('selected_attractions')
    hotel_nightly = data.get('hotel_nightly')
    res = build_structured_itinerary(
        dest,
        days=days,
        travelers=travelers,
        budget=budget,
        state=data.get('state') or '',
        selected_attractions=selected,
        custom_hotel_nightly=hotel_nightly,
    )
    return jsonify({'success': True, 'itinerary': res})


@app.route('/api/hotels/recommend', methods=['GET'])
def api_hotels_recommend():
    from utils.agents.tool_registry import _compute_hotel_recommendations
    location = (request.args.get('location') or 'Araku').strip()
    mode = (request.args.get('mode') or 'best_value').strip()
    try:
        max_price = int(request.args.get('max_price')) if request.args.get('max_price') else None
    except (TypeError, ValueError):
        max_price = None
    try:
        guests = int(request.args.get('guests') or 2)
        days = int(request.args.get('days') or 3)
        budget = int(request.args.get('budget') or 20000)
        min_rating = float(request.args.get('min_rating') or 0.0)
    except (TypeError, ValueError):
        guests, days, budget, min_rating = 2, 3, 20000, 0.0
    stays, rooms, nights = _compute_hotel_recommendations(
        location, mode=mode, max_price=max_price, guests=guests, min_rating=min_rating, budget=budget, days=days
    )
    return jsonify({'success': True, 'location': location, 'mode': mode, 'rooms_needed': rooms, 'nights': nights, 'hotels': stays})


@app.route('/api/trip/select-hotel', methods=['POST'])
def api_trip_select_hotel():
    from utils.agents.tool_registry import execute_registered_tool
    data = request.get_json(silent=True) or {}
    dest = (data.get('destination') or '').strip()
    hotel_name = (data.get('hotel_name') or '').strip()
    raw_sid = data.get('session_id') or 'default'
    res = execute_registered_tool(
        'compare_hotels',
        {'destination': dest or 'Araku', 'mode': 'best_value', 'hotel_name': hotel_name, 'select_top': True},
        session_id=_scoped_voice_session_id(raw_sid),
    )
    return jsonify(res), (200 if res.get('success') else 400)


@app.route('/api/voice-agent/turn', methods=['POST'])
def voice_agent_turn():
    data = request.get_json(silent=True) or {}
    user_message = (data.get('message') or data.get('user_message') or '').strip()
    language = data.get('language') or 'en-IN'
    session_id = _scoped_voice_session_id(data.get('session_id') or 'default')
    page_context = data.get('page_context') if isinstance(data.get('page_context'), dict) else {}
    stt_confidence = data.get('stt_confidence', 1.0)

    if not user_message:
        return {
            'success': False,
            'error': 'Please speak or type a travel request.',
            'reply': 'Please speak or type a travel request!'
        }, 400

    from utils.agents.tool_registry import run_gemini_concierge_turn
    return run_gemini_concierge_turn(
        user_message=user_message,
        language=language,
        session_id=session_id,
        page_context=page_context,
        stt_confidence=stt_confidence
    )


@app.route('/api/voice-agent/memory', methods=['GET'])
def voice_agent_memory():
    session_id = _scoped_voice_session_id(request.args.get('session_id') or 'default')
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
    session_id = _scoped_voice_session_id(data.get('session_id') or 'default')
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
    session_id = _scoped_voice_session_id(data.get('session_id') or 'default')
    keep_preferences = data.get('keep_preferences', True)
    from utils.travel_memory import reset_session
    fresh = reset_session(session_id=session_id, keep_preferences=bool(keep_preferences))
    return {
        'success': True,
        'session_id': session_id,
        **fresh
    }


@app.route('/api/voice-agent/providers', methods=['GET'])
def voice_agent_providers():
    """Returns centralized provider integration registry capabilities & live readiness."""
    from integrations import build_default_provider_registry
    service_type = (request.args.get('service_type') or '').strip().lower() or None
    providers = build_default_provider_registry().describe_all(service_type=service_type)
    return jsonify({'success': True, 'providers': providers})


@app.route('/api/voice-agent/ride-search', methods=['POST'])
@app.route('/api/voice-agent/ride-compare', methods=['POST'])
def voice_agent_ride_search():
    """
    Autonomous ride search & comparison endpoint supporting natural text queries or structured params,
    IntentUnderstandingAgent extraction, OSM/Google routing, provider registry checks, and optional async task mode.
    """
    from services.live_ride_service import RideSearchService
    from services.task_executor import DEFAULT_TASK_EXECUTOR
    from utils.agents.intent_agent import IntentUnderstandingAgent
    from utils.travel_memory import load_memory, update_ride_state

    data = request.get_json(silent=True) or {}
    raw_sid = data.get('session_id') or 'default'
    sid = _scoped_voice_session_id(raw_sid)
    mem = load_memory(session_id=sid)
    active = mem.get('active_plan') or {}
    rstate = mem.get('ride_state') or {}

    query = (data.get('query') or data.get('message') or '').strip()
    parsed = (
        IntentUnderstandingAgent.extract(
            query,
            active_plan=active,
            ride_state=rstate,
            language=data.get('language') or 'en-IN',
            use_local_ollama=bool(data.get('use_local_ollama', True)),
        )
        if query
        else {}
    )

    req_city = (data.get('city') or data.get('location') or parsed.get('city') or '').strip()
    prev_city = (rstate.get('city') or '').strip()
    same_city_mem = (not req_city) or (not prev_city) or (req_city.lower() in prev_city.lower()) or (prev_city.lower() in req_city.lower())

    pickup = (data.get('pickup') or parsed.get('pickup') or (rstate.get('pickup_location') if same_city_mem else '') or '').strip()
    dropoff = (data.get('dropoff') or data.get('destination') or parsed.get('destination') or (rstate.get('destination') if same_city_mem else '') or '').strip()
    city = (req_city or prev_city or active.get('destination') or '').strip()

    if city and (not pickup or not dropoff) and (query or data.get('allow_city_defaults')):
        from utils.rides import get_realistic_default_route
        def_pk, def_dp = get_realistic_default_route(city)
        if not pickup:
            pickup = def_pk
        if not dropoff or dropoff.lower() == city.lower():
            dropoff = def_dp

    if pickup == 'CURRENT_LOCATION' and not (data.get('pickup_lat') is not None and data.get('pickup_lon') is not None):
        return jsonify({
            'success': False,
            'task_status': 'needs_location',
            'missing_fields': ['pickup'],
            'message': 'Please enable location access or tell me your pickup landmark manually.',
            'intent_extracted': parsed,
        }), 400

    if not pickup or not dropoff:
        missing = []
        if not pickup:
            missing.append('pickup')
        if not dropoff:
            missing.append('dropoff')
        return jsonify({
            'success': False,
            'task_status': 'needs_input',
            'missing_fields': missing,
            'message': f"Please share your {' and '.join(missing)} so I can check ride options accurately.",
            'intent_extracted': parsed,
        }), 400

    try:
        passengers = max(1, min(50, int(data.get('passengers') or parsed.get('travelers') or rstate.get('passenger_count') or active.get('travelers') or 2)))
    except (TypeError, ValueError):
        passengers = 2
    try:
        luggage = max(0, min(30, int(data.get('luggage') if data.get('luggage') is not None else 1)))
    except (TypeError, ValueError):
        luggage = 1

    providers = data.get('providers') or parsed.get('providers') or None
    vehicle_type = (data.get('vehicle_type') or parsed.get('vehicle_type') or '').strip()
    sort_by = (data.get('sort_by') or ('fastest_pickup' if 'fast' in query.lower() else 'lowest_fare')).strip()
    p_coords = (
        (float(data['pickup_lat']), float(data['pickup_lon']))
        if (data.get('pickup_lat') is not None and data.get('pickup_lon') is not None)
        else None
    )
    allow_browser = bool(data.get('allow_browser', False))

    def _run_search(progress_cb=None):
        if progress_cb:
            progress_cb('UNDERSTANDING', f'Understanding route {pickup} to {dropoff}...')
        if progress_cb:
            progress_cb('EXECUTING', 'Checking authorized ride providers and route distance...')
        res = RideSearchService().search_and_compare(
            pickup=pickup,
            dropoff=dropoff,
            city=city,
            passengers=passengers,
            luggage=luggage,
            providers=providers if isinstance(providers, list) else None,
            vehicle_type=vehicle_type,
            sort_by=sort_by,
            pickup_coords=p_coords,
            allow_browser=allow_browser,
        )
        update_ride_state(
            {
                'city': res.get('destination') or city,
                'pickup_location': pickup,
                'destination': dropoff,
                'passenger_count': passengers,
                'passenger_confirmed': True,
            },
            session_id=sid,
        )
        return {
            'success': True,
            'intent': parsed.get('intent') or 'compare_rides',
            'task_status': 'completed',
            'message': res.get('recommendation_label') or 'Ride comparison completed.',
            'comparison': res,
            'results': res.get('verified_options') or [],
            'estimated_alternatives': res.get('estimated_alternatives') or [],
            'unavailable_providers': res.get('unavailable_providers') or [],
            'provider_registry': res.get('provider_registry') or [],
        }

    if data.get('async_mode'):
        rec = DEFAULT_TASK_EXECUTOR.submit_background(
            session_id=sid,
            intent=parsed.get('intent') or 'compare_rides',
            worker_fn=_run_search,
            initial_message=f'Searching rides from {pickup} to {dropoff}...',
        )
        return jsonify({'success': True, 'task_status': rec.state, 'task_id': rec.task_id, 'task': rec.to_dict()}), 202

    out = _run_search()
    out['intent_extracted'] = parsed
    return jsonify(out), 200


@app.route('/api/voice-agent/task-status/<task_id>', methods=['GET'])
def voice_agent_task_status(task_id):
    from services.task_executor import DEFAULT_TASK_EXECUTOR
    sid = _scoped_voice_session_id(request.args.get('session_id') or 'default')
    task = DEFAULT_TASK_EXECUTOR.get_task(task_id, session_id=sid)
    if not task:
        return jsonify({'success': False, 'error': 'Task not found for this session.'}), 404
    return jsonify({'success': True, 'task': task})


@app.route('/api/voice-agent/task-confirm', methods=['POST'])
def voice_agent_task_confirm():
    from services.task_executor import DEFAULT_TASK_EXECUTOR
    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    task_id = (data.get('task_id') or '').strip()
    if task_id:
        confirmed = DEFAULT_TASK_EXECUTOR.confirm_task(task_id, session_id=sid)
        if not confirmed:
            return jsonify({'success': False, 'error': 'Task not found for confirmation.'}), 404
        return jsonify({'success': True, 'task': confirmed, 'message': 'Confirmed by user.'})

    # Fallback: confirm pending action in travel_memory (e.g., Trip Diary or booking launch)
    from utils.agents.tool_registry import run_gemini_concierge_turn
    return jsonify(run_gemini_concierge_turn('yes confirm', session_id=sid))


@app.route('/api/voice-agent/task-cancel', methods=['POST'])
def voice_agent_task_cancel():
    from services.task_executor import DEFAULT_TASK_EXECUTOR
    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    task_id = (data.get('task_id') or '').strip()
    if task_id:
        cancelled = DEFAULT_TASK_EXECUTOR.cancel_task(task_id, session_id=sid)
        if not cancelled:
            return jsonify({'success': False, 'error': 'Task not found.'}), 404
        return jsonify({'success': True, 'task': cancelled, 'message': 'Task cancelled.'})

    from utils.travel_memory import set_session_fields
    set_session_fields({'pending_confirmation': None, 'pending_question': None}, session_id=sid)
    return jsonify({'success': True, 'message': 'Pending voice action cancelled.'})


@app.route('/api/voice-agent/location', methods=['POST'])
def voice_agent_location():
    """Handles explicit user geolocation coordinates, geocoding, reverse geocoding, and route calculation."""
    from integrations.location_service import LocationService
    from utils.travel_memory import update_ride_state

    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    action = (data.get('action') or '').strip().lower()

    if data.get('permission_denied'):
        return jsonify({
            'success': False,
            'permission_denied': True,
            'message': 'Location permission denied. Please tell me or type your pickup location manually.',
        }), 200

    if action == 'reverse' or (data.get('lat') is not None and data.get('lon') is not None and not data.get('dropoff')):
        try:
            lat = float(data['lat'])
            lon = float(data['lon'])
        except (KeyError, TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Valid numeric lat and lon are required.'}), 400
        geo = LocationService.reverse_geocode(lat, lon)
        if geo.get('pickup_label'):
            update_ride_state(
                {'pickup_location': geo['pickup_label'], 'city': geo.get('city') or ''},
                session_id=sid,
            )
        return jsonify(geo), 200

    if action == 'route' or (data.get('pickup') and data.get('dropoff')):
        rt = LocationService.calculate_route(
            pickup=str(data.get('pickup') or ''),
            dropoff=str(data.get('dropoff') or ''),
            city=str(data.get('city') or ''),
        )
        return jsonify({'success': True, **rt}), 200

    q = (data.get('query') or data.get('address') or '').strip()
    if not q:
        return jsonify({'success': False, 'error': 'Location query or coordinates required.'}), 400
    resolved = LocationService.geocode(q, city_hint=str(data.get('city') or ''))
    if not resolved:
        return jsonify({'success': False, 'error': f"Could not resolve location '{q}'. Please provide a clearer address."}), 404
    return jsonify({'success': True, 'location': resolved}), 200


@app.route('/api/voice-agent/trip-action', methods=['POST'])
def voice_agent_trip_action():
    """Structured intent + registered tool dispatch endpoint with intent extraction."""
    from utils.agents.intent_agent import IntentUnderstandingAgent
    from utils.agents.tool_registry import execute_registered_tool
    from utils.travel_memory import load_memory

    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    tool_name = (data.get('tool') or '').strip()
    args = data.get('args') if isinstance(data.get('args'), dict) else {}

    if not tool_name and data.get('message'):
        mem = load_memory(session_id=sid)
        parsed = IntentUnderstandingAgent.extract(
            str(data.get('message')),
            active_plan=mem.get('active_plan'),
            ride_state=mem.get('ride_state'),
            language=data.get('language') or 'en-IN',
            use_local_ollama=bool(data.get('use_local_ollama', True)),
        )
        intent_to_tool = {
            'plan_trip': 'create_trip_plan',
            'search_hotels': 'compare_hotels',
            'search_rides': 'compare_cabs',
            'compare_rides': 'compare_cabs',
            'check_weather': 'get_weather_info',
            'add_expense': 'record_expense',
            'expense_summary': 'show_expense_summary',
            'save_trip_to_diary': 'save_trip_to_diary',
            'discover_attractions': 'search_destinations',
            'compare_transport': 'show_travel_options',
            'modify_trip': 'regenerate_itinerary',
        }
        tool_name = intent_to_tool.get(parsed.get('intent'), '')
        if parsed.get('destination'):
            args.setdefault('destination', parsed['destination'])
        if parsed.get('pickup') and parsed.get('pickup') != 'CURRENT_LOCATION':
            args.setdefault('pickup', parsed['pickup'])
        if parsed.get('days'):
            args.setdefault('days', parsed['days'])
        if parsed.get('travelers'):
            args.setdefault('travelers', parsed['travelers'])
        if parsed.get('budget'):
            args.setdefault('budget', parsed['budget'])
        if not tool_name:
            return jsonify({'success': True, 'intent': parsed, 'message': 'Structured intent extracted.', 'executed': False}), 200

    res = execute_registered_tool(tool_name, args, session_id=sid)
    return jsonify(res), (200 if res.get('success') else 400)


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

    from utils.payment_gateway import get_payment_gateway_status, list_trip_gateway_orders
    payment_gateway_status = get_payment_gateway_status()
    gateway_orders = list_trip_gateway_orders(trip_id) if trip_id else []

    return render_template(
        'trip_diary.html',
        all_trips=all_trips,
        details=details,
        today_date=today_date,
        payment_gateway_status=payment_gateway_status,
        gateway_orders=gateway_orders,
    )


def _diary_totals_dict(updated):
    if not updated:
        return {
            'prebooked_total': 0.0,
            'on_trip_total': 0.0,
            'transport_total': 0.0,
            'estimated_transport_total': 0.0,
            'grand_total': 0.0,
            'budget': 0.0,
            'remaining_balance': 0.0,
            'over_budget': False,
            'budget_used_pct': 0.0,
            'per_person_share': 0.0,
            'travelers': 1,
        }
    return {
        'prebooked_total': updated.get('prebooked_total', 0.0),
        'on_trip_total': updated.get('on_trip_total', 0.0),
        'transport_total': updated.get('transport_total', 0.0),
        'estimated_transport_total': updated.get('estimated_transport_total', 0.0),
        'grand_total': updated.get('grand_total', 0.0),
        'budget': updated.get('budget', 0.0),
        'remaining_balance': updated.get('remaining_balance', 0.0),
        'over_budget': updated.get('over_budget', False),
        'budget_used_pct': updated.get('budget_used_pct', 0.0),
        'per_person_share': updated.get('per_person_share', 0.0),
        'travelers': updated.get('travelers', 1),
    }


@app.route('/trip-diary/create', methods=['POST'])
def trip_create():
    """Create a new trip timeline."""
    from utils.trip_tracker import create_or_update_trip
    dest = request.form.get('destination', '').strip()
    origin = request.form.get('origin', '').strip()
    start_date = request.form.get('start_date', '').strip()
    end_date = request.form.get('end_date', '').strip()
    travelers = int(request.form.get('travelers', 1) or 1)
    try:
        budget_val = float(request.form.get('budget', 0) or 0)
    except (ValueError, TypeError):
        budget_val = 0.0
    notes = request.form.get('notes', '').strip()

    if not dest or not start_date or not end_date:
        flash('Please provide Destination and Travel Dates.', 'warning')
        return redirect(url_for('trip_diary'))

    new_id = create_or_update_trip(dest, start_date, end_date, origin=origin, travelers=travelers, notes=notes, budget=budget_val)
    flash(f'Trip diary started for {dest}! Add pre-booked stays or start logging live expenses.', 'success')
    return redirect(url_for('trip_diary', trip_id=new_id))


@app.route('/trip-diary/update-budget', methods=['POST'])
def trip_update_budget():
    """Updates planned trip budget and recalculates live remaining balance."""
    from utils.trip_tracker import get_trip_details, update_trip_budget
    payload = request.get_json(silent=True) or request.form
    trip_id = str(payload.get('trip_id') or '').strip()
    try:
        new_budget = float(payload.get('budget') or 0)
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'Invalid budget value.'}), 400
    if not trip_id or new_budget < 0:
        return jsonify({'success': False, 'error': 'Invalid trip or negative budget.'}), 400
    update_trip_budget(trip_id, new_budget)
    updated = get_trip_details(trip_id)
    return jsonify({'success': True, **_diary_totals_dict(updated)})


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
            **_diary_totals_dict(updated),
        })

    flash(f'Added ₹{amount:.2f} for "{title}" to your trip diary!', 'success')
    return redirect(url_for('trip_diary', trip_id=trip_id))


@app.route('/api/trip-diary/estimate-transport', methods=['POST'])
def api_estimate_transport_to_budget():
    """
    Attaches a selected local transport indicative estimate to a trip's estimated budget
    WITHOUT recording an actual paid expense in `expenses`.
    """
    from utils.trip_tracker import add_estimated_transport, get_trip_details, get_all_trips
    payload = request.get_json(silent=True) or {}
    trip_id = str(payload.get('trip_id') or '').strip()
    if not trip_id:
        trips = get_all_trips()
        trip_id = trips[-1]['id'] if trips else ''
    transport_name = str(payload.get('transport_name') or '').strip()
    try:
        est_total = payload.get('estimated_total_cost')
        est_total_val = float(est_total) if est_total is not None else None
    except (TypeError, ValueError):
        est_total_val = None
    if not trip_id or not transport_name or est_total_val is None or est_total_val <= 0:
        return jsonify({
            'success': False,
            'error': 'Cannot attach estimate without valid trip_id, transport_name, and verified estimated cost.',
        }), 400

    entry = add_estimated_transport(
        trip_id=trip_id,
        transport_name=transport_name,
        estimated_total_cost=est_total_val,
        estimated_min_fare=payload.get('estimated_min_fare'),
        estimated_max_fare=payload.get('estimated_max_fare'),
        pickup=payload.get('pickup', ''),
        dropoff=payload.get('dropoff', ''),
        distance_km=payload.get('distance_km'),
        price_source=payload.get('price_source', ''),
        is_live=bool(payload.get('is_live', False)),
    )
    if not entry:
        return jsonify({'success': False, 'error': 'Trip not found.'}), 404
    updated = get_trip_details(trip_id)
    return jsonify({
        'success': True,
        'recorded_as_actual_payment': False,
        'estimate_entry': entry,
        **_diary_totals_dict(updated),
    })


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
            **_diary_totals_dict(updated),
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
        title = "UPI Merchant Payment"
    if not category:
        category = 'misc'

    if utr_ok:
        ver_status = 'utr_recorded'
        note_text = f'UTR Reference Recorded (#{utr}) — self-reported UPI ref'
    elif sms_ok:
        ver_status = 'sms_parsed'
        note_text = 'Parsed from PhonePe / Bank SMS text (local log)'
    else:
        ver_status = 'self_logged'
        note_text = f'Self-Confirmed UPI App / QR ({merchant_vpa}) — not gateway-verified'

    new_exp = add_expense(
        trip_id,
        title,
        amount,
        category=category,
        is_prebooked=False,
        payment_mode=payment_mode,
        notes=note_text,
        utr=utr if utr_ok else '',
        verification_status=ver_status,
    )
    updated = get_trip_details(trip_id)

    return jsonify({
        'success': True,
        'auto_captured': True,
        'gateway_verified': False,
        'verification_status': ver_status,
        'expense': new_exp,
        **_diary_totals_dict(updated),
    })


# ==============================================================================
# REGULATED PAYMENT GATEWAY ROUTES (RAZORPAY + STRIPE)
# ==============================================================================

def _credit_verified_gateway_order(order):
    """Idempotently records a cryptographically verified gateway payment in Trip Diary."""
    from utils.trip_tracker import add_expense, get_trip_details, is_duplicate_gateway_payment
    from utils.payment_gateway import attach_expense_to_order

    if not order:
        return None, None
    pay_id = order.get('payment_id') or order.get('provider_order_id') or ''
    if order.get('expense_id') or is_duplicate_gateway_payment(order['trip_id'], pay_id):
        details = get_trip_details(order['trip_id'])
        existing_exp = next(
            (e for e in (details.get('all_expenses') or []) if e.get('id') == order.get('expense_id') or (pay_id and e.get('gateway_payment_id') == pay_id)),
            None,
        ) if details else None
        return existing_exp, details

    gw_label = 'Razorpay Checkout' if order.get('gateway') == 'razorpay' else 'Stripe Checkout'
    cur = order.get('currency', 'INR')
    disp = order.get('amount_display', order.get('amount_inr', 0))
    orig_note = f" | Charged: {cur} {disp}" if cur != 'INR' else ""
    exp = add_expense(
        order['trip_id'],
        order['title'],
        order['amount_inr'],
        category=order.get('category', 'misc'),
        is_prebooked=False,
        payment_mode=f"{gw_label} ({cur})",
        notes=f"Gateway Verified via {order.get('verified_via', gw_label)} · Payment ID: {pay_id}{orig_note}",
        verification_status='gateway_verified',
        gateway=order.get('gateway', ''),
        gateway_order_id=order.get('provider_order_id', ''),
        gateway_payment_id=pay_id,
    )
    attach_expense_to_order(order['order_id'], exp['id'])
    details = get_trip_details(order['trip_id'])
    return exp, details


@app.route('/api/payments/config', methods=['GET'])
def api_payments_config():
    from utils.payment_gateway import get_payment_gateway_status
    return jsonify({'success': True, **get_payment_gateway_status()})


@app.route('/api/payments/create-order', methods=['POST'])
def api_payments_create_order():
    from utils.payment_gateway import create_razorpay_order, create_stripe_checkout_session
    from utils.trip_tracker import get_all_trips

    data = request.get_json(silent=True) or {}
    gateway = (data.get('gateway') or 'razorpay').strip().lower()
    trip_id = str(data.get('trip_id') or '').strip()
    if not trip_id:
        trips = get_all_trips()
        trip_id = trips[0]['id'] if trips else 'default'
    title = (data.get('title') or 'TripTics Travel Settlement').strip()
    category = (data.get('category') or 'misc').strip()
    currency = (data.get('currency') or ('INR' if gateway == 'razorpay' else 'USD')).strip().upper()
    try:
        amount = float(data.get('amount') or 0)
    except (ValueError, TypeError):
        amount = 0.0

    cur_u = _current_session_user()
    uid = cur_u['id'] if cur_u else None

    if gateway == 'razorpay':
        ok, msg, info = create_razorpay_order(trip_id, amount, title, category=category, user_id=uid)
    elif gateway == 'stripe':
        base_url = request.host_url.rstrip('/')
        s_url = f"{base_url}{url_for('trip_diary')}?trip_id={trip_id}&stripe_session_id={{CHECKOUT_SESSION_ID}}"
        c_url = f"{base_url}{url_for('trip_diary')}?trip_id={trip_id}&stripe_cancelled=1"
        ok, msg, info = create_stripe_checkout_session(
            trip_id,
            amount,
            currency=currency,
            title=title,
            category=category,
            success_url=s_url,
            cancel_url=c_url,
            user_id=uid,
        )
    else:
        return jsonify({'success': False, 'error': f'Unsupported payment gateway: {gateway}'}), 400

    if not ok:
        status_code = 503 if 'not configured' in msg.lower() else 400
        return jsonify({'success': False, 'error': msg}), status_code
    return jsonify({'success': True, 'message': msg, **(info or {})})


@app.route('/api/payments/razorpay/verify', methods=['POST'])
def api_payments_razorpay_verify():
    from utils.payment_gateway import verify_razorpay_checkout, list_trip_gateway_orders

    data = request.get_json(silent=True) or {}
    ok, msg, order, already_verified = verify_razorpay_checkout(
        data.get('razorpay_order_id'),
        data.get('razorpay_payment_id'),
        data.get('razorpay_signature'),
    )
    if not ok:
        return jsonify({'success': False, 'error': msg, 'already_verified': already_verified}), 409 if already_verified else 400

    exp, updated = _credit_verified_gateway_order(order)
    orders = list_trip_gateway_orders(order['trip_id']) if order else []
    return jsonify({
        'success': True,
        'gateway_verified': True,
        'already_verified': already_verified,
        'message': msg,
        'order': order,
        'expense': exp,
        'transactions': orders,
        **_diary_totals_dict(updated),
    })


@app.route('/api/payments/razorpay/failed', methods=['POST'])
def api_payments_razorpay_failed():
    from utils.payment_gateway import record_gateway_failure, get_order_by_provider_ref, list_trip_gateway_orders

    data = request.get_json(silent=True) or {}
    oid = data.get('order_id')
    recorded = record_gateway_failure(
        oid,
        reason=data.get('reason') or data.get('description') or 'payment.failed',
        payment_id=data.get('payment_id') or '',
    )
    order = get_order_by_provider_ref(oid) if oid else None
    txs = list_trip_gateway_orders(order['trip_id']) if order else []
    return jsonify({'success': True, 'recorded': recorded, 'order': order, 'transactions': txs})


@app.route('/api/payments/history', methods=['GET'])
def api_payments_history():
    from utils.payment_gateway import list_trip_gateway_orders
    trip_id = str(request.args.get('trip_id') or '').strip()
    if not trip_id:
        return jsonify({'success': True, 'transactions': []})
    return jsonify({'success': True, 'transactions': list_trip_gateway_orders(trip_id, limit=25)})


@app.route('/api/payments/stripe/verify', methods=['POST'])
def api_payments_stripe_verify():
    from utils.payment_gateway import verify_stripe_session, list_trip_gateway_orders

    data = request.get_json(silent=True) or {}
    ok, msg, order, already_verified = verify_stripe_session(data.get('session_id'))
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400

    exp, updated = _credit_verified_gateway_order(order)
    orders = list_trip_gateway_orders(order['trip_id']) if order else []
    return jsonify({
        'success': True,
        'gateway_verified': True,
        'already_verified': already_verified,
        'message': msg,
        'order': order,
        'expense': exp,
        'transactions': orders,
        **_diary_totals_dict(updated),
    })


@app.route('/api/payments/webhook/razorpay', methods=['POST'])
def api_payments_webhook_razorpay():
    from utils.payment_gateway import verify_razorpay_webhook

    raw_body = request.get_data() or b''
    sig = request.headers.get('X-Razorpay-Signature', '')
    ok, msg, order, _ = verify_razorpay_webhook(raw_body, sig)
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400
    if order:
        _credit_verified_gateway_order(order)
    return jsonify({'success': True, 'message': msg})


@app.route('/api/payments/webhook/stripe', methods=['POST'])
def api_payments_webhook_stripe():
    from utils.payment_gateway import verify_stripe_webhook

    raw_body = request.get_data() or b''
    sig = request.headers.get('Stripe-Signature', '')
    ok, msg, order, _ = verify_stripe_webhook(raw_body, sig)
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400
    if order:
        _credit_verified_gateway_order(order)
    return jsonify({'success': True, 'message': msg})


# ==============================================================================
# FUTURISTIC USER AUTHENTICATION, PASSWORD RESET & ADMIN CONSOLE ROUTES
# ==============================================================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    tab = request.args.get('tab', 'login').strip().lower()
    if tab not in ('login', 'admin', 'phone'):
        tab = 'login'
    next_url = request.args.get('next', '') or request.form.get('next', '')
    sms_gateway = get_sms_gateway_status()

    if request.method == 'POST':
        portal_tab = request.form.get('portal_tab', 'login').strip().lower()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))
        required_role = 'admin' if portal_tab == 'admin' else None

        ok, msg, user = authenticate_user(
            email,
            password,
            required_role=required_role,
            ip_address=request.remote_addr or '',
        )
        if not ok:
            return render_template('auth_portal.html', mode=portal_tab, error=msg, prefill_email=email, next_url=next_url)

        session.clear()
        session['user_id'] = user['id']
        session['user_role'] = user['role']
        session.permanent = remember
        flash(f"Welcome back, {user['name']}!", 'success')

        if _is_safe_next_url(next_url):
            return redirect(next_url)
        if user['role'] == 'admin':
            return redirect(url_for('admin_dashboard'))
        return redirect(url_for('account'))

    return render_template('auth_portal.html', mode=tab, next_url=next_url, sms_gateway=sms_gateway)


@app.route('/api/auth/send-phone-otp', methods=['POST'])
def api_send_phone_otp():
    data = request.get_json(silent=True) or {}
    raw_phone = (data.get('phone') or request.form.get('phone') or '').strip()
    cc = (data.get('country_code') or request.form.get('country_code') or '+91').strip() or '+91'
    purpose = (data.get('purpose') or 'login').strip()
    ok, msg, info = create_phone_otp(
        raw_phone,
        purpose=purpose,
        default_cc=cc,
        ip_address=request.remote_addr or '',
    )
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400
    return jsonify({
        'success': True,
        'message': msg,
        **(info or {}),
    })


@app.route('/api/auth/verify-phone-otp', methods=['POST'])
def api_verify_phone_otp():
    data = request.get_json(silent=True) or {}
    raw_phone = (data.get('phone') or request.form.get('phone') or '').strip()
    cc = (data.get('country_code') or request.form.get('country_code') or '+91').strip() or '+91'
    otp_code = (data.get('otp_code') or request.form.get('otp_code') or '').strip()
    name = (data.get('name') or request.form.get('name') or '').strip()
    home_city = (data.get('home_city') or request.form.get('home_city') or '').strip()
    verify_mode = (data.get('mode') or 'login').strip().lower()
    next_url = (data.get('next') or '').strip()

    attach_uid = None
    if verify_mode == 'attach':
        cur_u = _current_session_user()
        if not cur_u:
            return jsonify({'success': False, 'error': 'Please sign in first to verify a mobile number.'}), 401
        attach_uid = cur_u['id']

    ok, msg, user = verify_phone_otp(
        raw_phone,
        otp_code,
        default_cc=cc,
        name=name,
        home_city=home_city,
        attach_user_id=attach_uid,
        ip_address=request.remote_addr or '',
    )
    if not ok or not user:
        return jsonify({'success': False, 'error': msg}), 400

    if not attach_uid:
        session.clear()
        session['user_id'] = user['id']
        session['user_role'] = user['role']
        session.permanent = True

    dest_url = next_url if _is_safe_next_url(next_url) else (
        url_for('admin_dashboard') if user.get('role') == 'admin' and not attach_uid else url_for('account')
    )
    return jsonify({
        'success': True,
        'message': msg,
        'redirect_url': dest_url,
        'user': {
            'id': user['id'],
            'name': user['name'],
            'email': user['email'],
            'phone': user.get('phone', ''),
            'phone_verified': bool(user.get('phone_verified')),
            'role': user['role'],
        },
    })


@app.route('/register', methods=['GET', 'POST'])
def register():
    next_url = request.args.get('next', '') or request.form.get('next', '')
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        home_city = request.form.get('home_city', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if password != confirm_password:
            return render_template(
                'auth_portal.html',
                mode='register',
                error='Passwords do not match.',
                prefill_name=name,
                prefill_email=email,
                prefill_city=home_city,
                next_url=next_url,
            )

        ok, msg, user = register_user(
            name=name,
            email=email,
            password=password,
            home_city=home_city,
            role='traveler',
            ip_address=request.remote_addr or '',
        )
        if not ok:
            return render_template(
                'auth_portal.html',
                mode='register',
                error=msg,
                prefill_name=name,
                prefill_email=email,
                prefill_city=home_city,
                next_url=next_url,
            )

        session.clear()
        session['user_id'] = user['id']
        session['user_role'] = user['role']
        session.permanent = True
        flash(f"Account created! Welcome to TripTics, {user['name']}.", 'success')
        if _is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for('account'))

    return render_template('auth_portal.html', mode='register', next_url=next_url)


def _handle_send_reset_otp(email, ip_address):
    """Creates and emails a 5-minute OTP via Gmail SMTP without leaking OTPs or user existence."""
    email_cfg = get_email_gateway_status()
    if not email_cfg.get('configured'):
        return False, 503, 'Email delivery is not configured yet. Set GMAIL_SMTP_USER and GMAIL_APP_PASSWORD in .env.', {}

    ok, msg, reset_info = create_password_reset(
        email,
        ip_address=ip_address,
        ttl_minutes=5,
        cooldown_seconds=60,
        hourly_limit=8,
    )
    if not ok:
        code = 429 if ('wait' in msg.lower() or 'too many' in msg.lower()) else 400
        return False, code, msg, reset_info or {}

    if reset_info:
        sent, send_msg = send_password_reset_otp_email(
            to_email=reset_info['email'],
            recipient_name=reset_info['name'],
            otp_code=reset_info['otp_code'],
            ttl_minutes=reset_info['expires_minutes'],
        )
        if not sent:
            revoke_password_reset(reset_info.get('reset_id'))
            return False, 502, send_msg, {}

    generic_msg = 'If an account matches that email address, a 6-digit verification code has been sent via email. It expires in 5 minutes.'
    return True, 200, generic_msg, {'expires_seconds': 300, 'cooldown_seconds': 60}


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    email_gateway = get_email_gateway_status()
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        ok, _, msg, meta = _handle_send_reset_otp(email, request.remote_addr or '')
        if not ok:
            return render_template(
                'auth_portal.html',
                mode='forgot',
                forgot_stage='request',
                error=msg,
                prefill_email=email,
                email_gateway=email_gateway,
            )

        return render_template(
            'auth_portal.html',
            mode='forgot',
            forgot_stage='verify',
            prefill_email=email.strip().lower(),
            success_msg=msg,
            expires_seconds=meta.get('expires_seconds', 300),
            cooldown_seconds=meta.get('cooldown_seconds', 60),
            email_gateway=email_gateway,
        )

    return render_template('auth_portal.html', mode='forgot', forgot_stage='request', email_gateway=email_gateway)


@app.route('/api/auth/forgot-password/send-otp', methods=['POST'])
def api_forgot_send_otp():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or request.form.get('email') or '').strip()
    ok, status_code, msg, meta = _handle_send_reset_otp(email, request.remote_addr or '')
    if not ok:
        return jsonify({'success': False, 'error': msg, **meta}), status_code
    return jsonify({
        'success': True,
        'message': msg,
        'expires_seconds': meta.get('expires_seconds', 300),
        'cooldown_seconds': meta.get('cooldown_seconds', 60),
    })


@app.route('/api/auth/forgot-password/verify-otp', methods=['POST'])
def api_forgot_verify_otp():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or request.form.get('email') or '').strip()
    otp_code = (data.get('otp_code') or request.form.get('otp_code') or '').strip()

    ok, msg, info = verify_password_reset_otp(email, otp_code, ip_address=request.remote_addr or '')
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400

    session['pw_reset_grant'] = info['reset_grant']
    session['pw_reset_email'] = info['email']
    return jsonify({
        'success': True,
        'message': msg,
        'email': info['email'],
    })


@app.route('/api/auth/forgot-password/reset', methods=['POST'])
def api_forgot_complete_reset():
    data = request.get_json(silent=True) or {}
    email = (session.get('pw_reset_email') or data.get('email') or '').strip()
    reset_grant = session.get('pw_reset_grant') or ''
    otp_code = (data.get('otp_code') or '').strip()
    new_pw = data.get('new_password') or ''
    confirm_pw = data.get('confirm_password') or ''

    if new_pw != confirm_pw:
        return jsonify({'success': False, 'error': 'Passwords do not match.'}), 400

    ok, msg = complete_password_reset(
        new_password=new_pw,
        email=email,
        otp_code=otp_code,
        reset_grant=reset_grant,
        ip_address=request.remote_addr or '',
    )
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400

    session.pop('pw_reset_grant', None)
    session.pop('pw_reset_email', None)
    return jsonify({
        'success': True,
        'message': msg,
        'redirect_url': url_for('login', tab='admin'),
    })


@app.route('/reset-password', methods=['GET', 'POST'])
def reset_password():
    token = request.args.get('token', '') or request.form.get('token', '')
    prefill_email = request.args.get('email', '') or request.form.get('email', '')
    if request.method == 'POST':
        otp_code = request.form.get('otp_code', '').strip()
        new_pw = request.form.get('new_password', '')
        confirm_pw = request.form.get('confirm_password', '')

        if new_pw != confirm_pw:
            return render_template(
                'auth_portal.html',
                mode='reset',
                token=token,
                prefill_email=prefill_email,
                error='Passwords do not match.',
            )

        ok, msg = complete_password_reset(
            new_password=new_pw,
            token=token,
            email=prefill_email,
            otp_code=otp_code,
            ip_address=request.remote_addr or '',
        )
        if not ok:
            return render_template(
                'auth_portal.html',
                mode='reset',
                token=token,
                prefill_email=prefill_email,
                error=msg,
            )
        flash(msg, 'success')
        return redirect(url_for('login'))

    return render_template('auth_portal.html', mode='reset', token=token, prefill_email=prefill_email)


@app.route('/logout')
def logout():
    user = _current_session_user()
    if user:
        log_auth_event(user['email'], 'logout', 'User signed out', ip_address=request.remote_addr or '')
    session.clear()
    flash('You have signed out cleanly.', 'info')
    return redirect(url_for('login'))


@app.route('/account', methods=['GET', 'POST'])
@login_required
def account():
    user = _current_session_user()
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        home_city = request.form.get('home_city', '').strip()
        current_pw = request.form.get('current_password', '')
        new_pw = request.form.get('new_password', '')
        confirm_pw = request.form.get('confirm_password', '')

        if new_pw and new_pw != confirm_pw:
            return render_template('account.html', user=user, error='New passwords do not match.')

        ok, msg = update_user_profile_or_password(
            user_id=user['id'],
            name=name,
            home_city=home_city,
            current_password=current_pw,
            new_password=new_pw,
        )
        if not ok:
            return render_template('account.html', user=user, error=msg)
        flash(msg, 'success')
        return redirect(url_for('account'))

    from utils.trip_tracker import get_all_trips
    saved_trips = get_all_trips()
    return render_template('account.html', user=user, saved_trips=saved_trips, sms_gateway=get_sms_gateway_status())


@app.route('/admin')
@admin_required
def admin_dashboard():
    admin_user = _current_session_user()
    users = list_all_users()
    audit_logs = list_recent_audit_logs(limit=25)

    from utils.trip_tracker import get_all_trips
    trips = get_all_trips()

    # Load real runtime cache telemetry safely without touching files
    base_dir = os.path.dirname(os.path.abspath(__file__))
    photo_count = 0
    voice_sessions = 0
    try:
        with open(os.path.join(base_dir, 'data', 'verified_photos_cache.json'), 'r', encoding='utf-8') as f:
            photo_count = len(json.load(f))
    except Exception:
        pass
    try:
        with open(os.path.join(base_dir, 'data', 'agent_memory.json'), 'r', encoding='utf-8') as f:
            voice_sessions = len((json.load(f) or {}).get('sessions', {}))
    except Exception:
        pass

    dest_records = destinations_df[['Destination', 'State', 'Type', 'Avg_Hotel_Per_Day', 'Crowd_Level']].head(30).to_dict('records')
    telemetry = {
        'total_users': len(users),
        'active_users': sum(1 for u in users if int(u.get('is_active', 0)) == 1),
        'admin_count': sum(1 for u in users if u.get('role') == 'admin'),
        'total_destinations': len(destinations_df),
        'total_states': len(STATE_INFO),
        'saved_trips': len(trips),
        'voice_sessions': voice_sessions,
        'cached_photos': photo_count,
    }
    return render_template(
        'admin_dashboard.html',
        admin_user=admin_user,
        users=users,
        audit_logs=audit_logs,
        trips=trips[:15],
        dest_records=dest_records,
        telemetry=telemetry,
    )


@app.route('/admin/users/<int:user_id>/role', methods=['POST'])
@admin_required
def admin_update_role(user_id):
    admin_user = _current_session_user()
    next_role = request.form.get('role', 'traveler').strip().lower()
    ok, msg = admin_set_user_role(user_id, next_role, actor_user_id=admin_user['id'])
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/users/<int:user_id>/status', methods=['POST'])
@admin_required
def admin_toggle_status(user_id):
    admin_user = _current_session_user()
    ok, msg = admin_toggle_user_status(user_id, actor_user_id=admin_user['id'])
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('admin_dashboard'))


@app.route('/trip-rescue')
def trip_rescue_page():
    """Legacy Trip Rescue route redirects cleanly to Trip Diary."""
    return redirect(url_for('trip_diary'))


@app.route('/api/trip-health', methods=['GET'])
def api_trip_health():
    from utils.agents.trip_rescue import compute_trip_health
    sid = _scoped_voice_session_id(request.args.get('session_id') or 'default')
    trip_id = (request.args.get('trip_id') or '').strip() or None
    return jsonify({'success': True, 'health': compute_trip_health(session_id=sid, trip_id=trip_id)})


@app.route('/api/trip-rescue/propose', methods=['POST'])
def api_trip_rescue_propose():
    from utils.agents.trip_rescue import propose_trip_rescue
    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    prot = data.get('protected_attractions') if isinstance(data.get('protected_attractions'), list) else None
    prop = propose_trip_rescue(session_id=sid, trip_id=data.get('trip_id'), protected_attractions=prot)
    if not prop.get('success'):
        return jsonify(prop), 400
    return jsonify({'success': True, 'proposal': prop}), 200


@app.route('/api/trip-rescue/apply', methods=['POST'])
def api_trip_rescue_apply():
    from utils.agents.trip_rescue import apply_trip_rescue
    data = request.get_json(silent=True) or {}
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    prop = data.get('proposal')
    res = apply_trip_rescue(prop, session_id=sid)
    if not res.get('success'):
        return jsonify(res), 400
    return jsonify(res), 200


@app.route('/api/attractions/lock', methods=['POST'])
def api_attractions_lock():
    from utils.agents.tool_registry import execute_registered_tool
    data = request.get_json(silent=True) or {}
    attr_name = (data.get('attraction_name') or '').strip()
    if not attr_name:
        return jsonify({'success': False, 'error': 'Attraction name is required.'}), 400
    sid = _scoped_voice_session_id(data.get('session_id') or 'default')
    res = execute_registered_tool('lock_attraction', {'attraction_name': attr_name}, session_id=sid)
    return jsonify(res), (200 if res.get('success') else 400)


@app.route('/api/trip-rescue/export', methods=['GET'])
def api_trip_rescue_export():
    """Exports ONLY non-PII public itinerary summary & budget outline (session-isolated)."""
    from utils.travel_memory import load_memory
    sid = _scoped_voice_session_id(request.args.get('session_id') or 'default')
    mem = load_memory(session_id=sid)
    active = mem.get('active_plan') or {}
    safe_export = {
        'platform': 'TripTics',
        'destination': active.get('destination'),
        'starting_city': active.get('starting_city'),
        'days': active.get('days'),
        'travelers': active.get('travelers'),
        'target_budget_inr': active.get('budget'),
        'estimated_total_inr': active.get('estimated_total'),
        'locked_attractions': active.get('locked_attractions') or [],
        'selected_attractions': active.get('selected_attractions') or [],
        'itinerary_days': active.get('itinerary_days') or [],
        'cost_breakdown': active.get('cost_breakdown') or {},
        'disclaimer': 'Indicative public itinerary export — private user details & transaction records excluded.',
    }
    return jsonify({'success': True, 'itinerary_export': safe_export}), 200


if __name__ == '__main__':
    debug_flag = os.environ.get('FLASK_DEBUG', '0').lower() in ('1', 'true', 'yes')
    app.run(host='0.0.0.0', port=5000, debug=debug_flag, use_reloader=False)
