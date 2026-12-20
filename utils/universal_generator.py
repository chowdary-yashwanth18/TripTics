import urllib.request
import urllib.parse
import json
import hashlib
import random

def categorize_places(places_list):
    import re
    from collections import defaultdict
    categorized = defaultdict(list)
    seen_norm = set()

    for place in places_list:
        place = str(place or "").strip()
        if not place:
            continue
        norm = re.sub(r"[^a-z0-9]+", " ", re.sub(r"\([^)]*\)", "", place.lower())).strip()
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        lower_place = place.lower()
        if any(re.search(rf'\b{w}\b', lower_place) for w in ['fall', 'falls', 'waterfall', 'waterfalls', 'cascade', 'cascades']):
            categorized["Waterfalls & Cascades"].append(place)
        elif any(w in lower_place for w in [
            'waterpark', 'water park', 'amusement', 'wonderla', 'fun world', 'snow city', 'snow park',
            'planetarium', 'science centre', 'science center', 'aquarium', 'film city', 'wet\'njoy',
            'wet n joy', 'aquatica', 'water kingdom', 'adventure island', 'imagicaa', 'wild wadi', 'disney',
            'universal studios', 'marina bay', 'lotus', 'safari world'
        ]):
            categorized["Waterparks, Science & Family Fun"].append(place)
        elif any(w in lower_place for w in ['zoo', 'zoological', 'wildlife', 'sanctuary', 'national park', 'tiger reserve', 'safari', 'butterfly', 'biological park', 'bird park', 'aquaria']):
            categorized["Zoos & Wildlife Sanctuaries"].append(place)
        elif any(w in lower_place for w in ['botanical', 'garden', 'gardens', 'park', 'lake', 'backwater', 'reservoir', 'dam', 'nature']):
            categorized["Parks, Gardens & Lakes"].append(place)
        elif any(w in lower_place for w in ['beach', 'coast', 'shore', 'island', 'cliff', 'sea', 'bay']):
            categorized["Beaches & Coastal Spots"].append(place)
        elif any(re.search(rf'\b{w}\b', lower_place) for w in ['temple', 'temples', 'swamy', 'shrine', 'mandir', 'kovil', 'church', 'basilica', 'cathedral', 'mosque', 'dargah', 'gurudwara', 'monastery', 'iskcon', 'ashram', 'peetha', 'peetham', 'jyotirlinga', 'gudi']):
            categorized["Temples & Spiritual Landmarks"].append(place)
        elif any(re.search(rf'\b{w}\b', lower_place) for w in ['mall', 'market', 'marketcity', 'bazaar', 'shopping', 'street', 'chowk', 'plaza', 'emporium', 'ub city', 'mg road', 'commercial street']):
            categorized["Markets & Shopping Hangouts"].append(place)
        elif any(w in lower_place for w in ['palace', 'fort', 'museum', 'heritage', 'monument', 'memorial', 'arch', 'soudha', 'gate', 'cave', 'caves', 'ruins']):
            categorized["Palaces, Forts & Heritage"].append(place)
        elif any(re.search(rf'\b{w}\b', lower_place) for w in ['view', 'viewpoint', 'hill', 'hills', 'peak', 'point', 'valley', 'mountain', 'kailasagiri', 'nose', 'trek']):
            categorized["Scenic & View Points"].append(place)
        else:
            categorized["Famous Landmarks"].append(place)

    return {k: v for k, v in categorized.items() if v}

def generate_universal_destination(place_name, skip_attractions=False):
    """
    Attempts to generate a realistic destination profile for ANY place on Earth 
    using the Wikipedia API and deterministic hashing. Falls back to a generic description
    if Wikipedia API fails.
    """
    # Clean up place name
    place_name = place_name.strip().title()
    formatted_place = place_name.replace(' ', '_')
    
    title = place_name
    extract = f"A beautiful destination located in {title}."
    
    # Ping Wikipedia API
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(formatted_place)}"
    req = urllib.request.Request(url, headers={'User-Agent': 'TripTics/1.0 (test@example.com)'})
    
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode())
            if data.get('type') not in ['disambiguation', 'no-extract']:
                title = data.get('title', place_name)
                extract = data.get('extract', extract)
    except Exception as e:
        print("Universal Generator Wikipedia Fetch Error:", e)
        # We continue even on error to ensure ANY location works!

    try:
        # Deterministic pseudo-random generation based on place name hash
        # This ensures if they search "Greenland" twice, costs remain the same
        hash_val = int(hashlib.md5(title.encode('utf-8')).hexdigest(), 16)
        random.seed(hash_val)
        
        # Generate costs (realistic ranges based on currency)
        from utils.currency import get_currency_info
        currency = get_currency_info(title)
        
        if currency['code'] in ['USD', 'EUR', 'GBP', 'CHF']:
            travel = random.randint(40000, 100000)
            hotel = random.randint(8000, 35000)
            food = random.randint(3000, 10000)
            local_transport = random.randint(1000, 5000)
            shopping = random.randint(5000, 25000)
        elif currency['code'] in ['AED', 'SGD', 'AUD', 'CAD', 'JPY']:
            travel = random.randint(15000, 50000)
            hotel = random.randint(6000, 25000)
            food = random.randint(2000, 8000)
            local_transport = random.randint(800, 4000)
            shopping = random.randint(3000, 20000)
        elif currency['code'] != 'INR':
            travel = random.randint(10000, 40000)
            hotel = random.randint(4000, 15000)
            food = random.randint(1500, 6000)
            local_transport = random.randint(500, 3000)
            shopping = random.randint(2000, 15000)
        else:
            travel = random.randint(1500, 15000)
            hotel = random.randint(1000, 10000)
            food = random.randint(500, 3000)
            local_transport = random.randint(200, 2000)
            shopping = random.randint(500, 5000)
        
        dest_type = random.choice(['City', 'Nature', 'Historical', 'Beach', 'Adventure'])
        crowd = random.choice(['Low', 'Medium', 'High'])
        family = random.choice(['Yes', 'No'])
        accom_type = random.choice(['Boutique Hotel', 'Standard Hotel', 'Resort', 'Guesthouse', 'Homestay'])
        
        # Base attractions
        attractions = f"The central hub of {title}, vibrant local markets, and historic landmarks."
        if 'araku' in title.lower() or 'aruku' in title.lower():
            attractions = "Araku Pinery, Coffee Museum, Borra Caves, Padmapuram Gardens, Galikonda View Point, Cheparai Waterfalls, Madagada Sunrise View Point, Kothapalli Waterfalls, Tribal Museum, Katiki Waterfalls"
            
        # Base DataFrame row
        dest_row = {
            'Destination': f"Downtown {title}",
            'State': title,
            'Type': dest_type,
            'Avg_Travel_Cost': travel,
            'Avg_Hotel_Per_Day': hotel,
            'Avg_Food_Per_Day_Per_Person': food,
            'Avg_Local_Travel_Per_Day': local_transport,
            'Avg_Shopping_Cost': shopping,
            'Attractions': attractions,
            'Crowd_Level': crowd,
            'Family_Friendly': family,
            'Accommodation_Type': accom_type,
            'Shopping_Items': "Local souvenirs, postcards, and regional specialties"
        }
        
        # Three destinations to give them options
        dest_row_2 = dest_row.copy()
        dest_row_2['Destination'] = f"Scenic Outskirts of {title}"
        dest_row_2['Type'] = 'Nature'
        dest_row_2['Avg_Travel_Cost'] = travel + random.randint(100, 500)
        dest_row_2['Avg_Hotel_Per_Day'] = hotel - random.randint(100, 500)
        dest_row_2['Attractions'] = f"Beautiful natural landscapes and trails surrounding {title}."
        dest_row_2['Accommodation_Type'] = 'Eco-Resort / Cabin'
        
        dest_row_3 = dest_row.copy()
        dest_row_3['Destination'] = f"Historic District of {title}"
        dest_row_3['Type'] = 'Historical'
        dest_row_3['Avg_Hotel_Per_Day'] = hotel + random.randint(100, 1000)
        dest_row_3['Attractions'] = f"Museums, old town architecture, and cultural heritage sites of {title}."
        dest_row_3['Accommodation_Type'] = 'Heritage Hotel'
        
        # Fetch exact location banner image using verified photo cache / Wikipedia API (NEVER fall back to generic foreign lake boats)
        from utils.image_fetcher import fetch_image_meta
        meta_hero = fetch_image_meta(title, limit=1, allow_network=True)
        if (not meta_hero or not meta_hero.get('is_exact')) and title.lower() != place_name.lower():
            meta_hero = fetch_image_meta(place_name, limit=1, allow_network=True)
        image_url = meta_hero['urls'][0] if meta_hero and meta_hero.get('is_exact') and meta_hero.get('urls') else ""

        # Use real attractions for Must Visit Places (CSV + Registry + Wikipedia) — skipped if caller already has CSV attractions
        must_visit = []
        if not skip_attractions:
            from utils.places_api import get_tourist_attractions
            attractions_list, _ = get_tourist_attractions(title, limit=25)
            if attractions_list:
                must_visit = [attr["name"] for attr in attractions_list if "mock_id" not in attr.get("place_id", "") and "indicative_" not in attr.get("place_id", "")]

        if not must_visit and ('araku' in title.lower() or 'aruku' in title.lower()):
            must_visit = [
                "Araku Pinery", "Coffee Museum", "Borra Caves", "Padmapuram Gardens",
                "Galikonda View Point", "Cheparai Waterfalls", "Madagada Sunrise View Point",
                "Kothapalli Waterfalls", "Tribal Museum", "Katiki Waterfalls"
            ]
            
        # Dynamic State Info
        dynamic_state_info = {
            "title": f"Discover {title}",
            "description": extract,
            "color": random.choice(["primary", "success", "info", "warning", "dark"]),
            "must_visit": categorize_places(must_visit),
            "image_url": image_url
        }
        
        return {
            'rows': [dest_row, dest_row_2, dest_row_3],
            'state_info': dynamic_state_info
        }
        
    except Exception as e:
        print("Universal Generator Logic Error:", e)
        return None
