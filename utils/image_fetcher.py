import urllib.request
import urllib.parse
import json
import re

# In-memory cache so repeated lookups for the same place/hotel return instantly
_IMAGE_CACHE = {}

# Curated, verified landscape & hospitality fallback collections keyed by theme
THEME_FALLBACK_IMAGES = {
    "waterfall": [
        "https://images.unsplash.com/photo-1432405972618-c60b0225b8f9?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1511497584788-876760111969?auto=format&fit=crop&w=1200&q=80"
    ],
    "beach": [
        "https://images.unsplash.com/photo-1507525428034-b723cf961d3e?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1519046904884-53103b34b206?auto=format&fit=crop&w=1200&q=80"
    ],
    "backwater": [
        "https://images.unsplash.com/photo-1602216056096-3b40cc0c9944?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1593693397690-362cb9666fc2?auto=format&fit=crop&w=1200&q=80"
    ],
    "temple": [
        "https://images.unsplash.com/photo-1582510003544-4d00b1f74d6d?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1629851603513-fdfab5047b4d?auto=format&fit=crop&w=1200&q=80"
    ],
    "heritage": [
        "https://images.unsplash.com/photo-1524492412937-b28074a5d7da?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1599661046289-e31897846e41?auto=format&fit=crop&w=1200&q=80"
    ],
    "hill": [
        "https://images.unsplash.com/photo-1544735716-392fe2489ffa?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1464822759023-fed622ff2c3b?auto=format&fit=crop&w=1200&q=80"
    ],
    "wildlife": [
        "https://images.unsplash.com/photo-1516426122078-c23e76319801?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1549366021-9f761d450615?auto=format&fit=crop&w=1200&q=80"
    ],
    "hotel": [
        "https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1618773928121-c32242e63f39?auto=format&fit=crop&w=1200&q=80"
    ],
    "default": [
        "https://images.unsplash.com/photo-1476514525535-07fb3b4ae5f1?auto=format&fit=crop&w=1200&q=80"
    ]
}

BAD_MEDIA_TERMS = [
    'map', 'logo', 'flag', 'coat_of_arms', 'diagram', 'icon', 'symbol',
    'stamp', 'sign', 'chart', 'poster', 'seal', 'emblem', 'location_map',
    'Locator', 'locator', 'blank', 'silhouette', 'graph', 'portrait_of'
]


def _is_valid_image_url(url):
    """Validates that a URL points to a photo and excludes PDF, SVG, vectors, or maps/logos."""
    if not url or not isinstance(url, str):
        return False
    lower_url = url.lower()
    if any(bad in lower_url for bad in ['.pdf', '.svg', '.tif', '.tiff', '.ogv', '.webm', '.doc', '.docx', 'coat_of_arms', 'map_of', 'logo_of', 'locator_map', 'flag_of']):
        return False
    return lower_url.startswith('http://') or lower_url.startswith('https://') or lower_url.startswith('/')


def _get_themed_fallback(query_str):
    """Selects category-relevant fallback photos based on query keywords when live search returns nothing."""
    q = (query_str or '').lower()
    if any(k in q for k in ['hotel', 'resort', 'palace hotel', 'inn', 'residency', 'villa', 'lodge', 'suites', 'taj ', 'leela', 'itc ', 'marriott', 'novotel', 'radisson', 'oberoi', 'hyatt', 'stay']):
        return list(THEME_FALLBACK_IMAGES["hotel"])
    if any(k in q for k in ['backwater', 'alleppey', 'alappuzha', 'kumarakom', 'vembanad', 'ashtamudi', 'houseboat', 'munroe']):
        return list(THEME_FALLBACK_IMAGES["backwater"])
    if any(k in q for k in ['waterfall', 'falls', 'cascade', 'athirappilly', 'dudhsagar', 'jog']):
        return list(THEME_FALLBACK_IMAGES["waterfall"])
    if any(k in q for k in ['beach', 'cliff', 'kovalam', 'varkala', 'marari', 'goa', 'baga', 'calangute', 'palolem', 'gokarna']):
        return list(THEME_FALLBACK_IMAGES["beach"])
    if any(k in q for k in ['temple', 'mandir', 'gudi', 'kovil', 'church', 'cathedral', 'basilica', 'mosque', 'dargah', 'gurudwara', 'sabarimala', 'guruvayur', 'tirumala', 'padmanabhaswamy']):
        return list(THEME_FALLBACK_IMAGES["temple"])
    if any(k in q for k in ['fort', 'palace', 'monument', 'museum', 'charminar', 'taj mahal', 'qutub', 'bekal', 'hawa mahal', 'synagogue']):
        return list(THEME_FALLBACK_IMAGES["heritage"])
    if any(k in q for k in ['hill', 'tea', 'munnar', 'wayanad', 'vagamon', 'ooty', 'coorg', 'araku', 'peak', 'valley', 'shimla', 'manali']):
        return list(THEME_FALLBACK_IMAGES["hill"])
    if any(k in q for k in ['wildlife', 'sanctuary', 'national park', 'zoo', 'safari', 'tiger', 'periyar', 'eravikulam', 'gir', 'kaziranga']):
        return list(THEME_FALLBACK_IMAGES["wildlife"])
    return list(THEME_FALLBACK_IMAGES["default"])


def _fetch_wikipedia_images(query_str, urls, limit):
    """Queries Wikipedia Search + Page Summary API for authoritative lead photographs."""
    try:
        wiki_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(query_str)}&utf8=&format=json&srlimit=3"
        req = urllib.request.Request(wiki_url, headers={'User-Agent': 'TripTics/1.0 (travel@triptics.org)'})
        with urllib.request.urlopen(req, timeout=3) as response:
            data = json.loads(response.read().decode())
            results = data.get('query', {}).get('search', [])
            for r in results[:2]:
                title = r['title']
                sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title.replace(' ', '_'))}"
                req2 = urllib.request.Request(sum_url, headers={'User-Agent': 'TripTics/1.0 (travel@triptics.org)'})
                with urllib.request.urlopen(req2, timeout=3) as response2:
                    data2 = json.loads(response2.read().decode())
                    img = data2.get('originalimage', {}).get('source') or data2.get('thumbnail', {}).get('source')
                    if img and _is_valid_image_url(img):
                        low_t = img.lower()
                        if not any(bad in low_t for bad in ['map', 'flag', 'coat_of_arms', 'logo', 'diagram']):
                            if img not in urls:
                                urls.append(img)
                                if len(urls) >= limit:
                                    return
    except Exception:
        pass


def _fetch_commons_images(query_str, urls, limit):
    """Queries Wikimedia Commons file namespace for crisp photographs."""
    try:
        commons_url = (
            f"https://commons.wikimedia.org/w/api.php?action=query&generator=search"
            f"&gsrsearch={urllib.parse.quote(query_str)}&gsrnamespace=6&gsrlimit=12"
            f"&prop=imageinfo&iiprop=url|mime&format=json"
        )
        req = urllib.request.Request(commons_url, headers={'User-Agent': 'TripTics/1.0 (travel@triptics.org)'})
        with urllib.request.urlopen(req, timeout=3) as response:
            data = json.loads(response.read().decode())
            pages = data.get('query', {}).get('pages', {})
            for _, pinfo in pages.items():
                ii = pinfo.get('imageinfo', [])
                if ii and ii[0].get('mime') in ['image/jpeg', 'image/jpg', 'image/png', 'image/webp']:
                    file_url = ii[0].get('url', '')
                    title = pinfo.get('title', '').lower()
                    if _is_valid_image_url(file_url) and not any(bad.lower() in title for bad in BAD_MEDIA_TERMS):
                        if file_url not in urls:
                            urls.append(file_url)
                            if len(urls) >= limit:
                                return
    except Exception:
        pass


def fetch_image(query, limit=3):
    """
    Dynamically fetches exact photographs for any hotel, landmark, temple, or destination query.
    Priority: Google Places Photos API -> Wikipedia Lead Article -> Wikimedia Commons -> Theme-Matched Fallback.
    Results are cached in memory for instant repeated retrieval.
    """
    if not query:
        return list(THEME_FALLBACK_IMAGES["default"])

    query_str = re.sub(r'[(),]+', ' ', str(query)).strip()
    query_str = re.sub(r'\s+', ' ', query_str)
    cache_key = (query_str.lower(), int(limit))
    if cache_key in _IMAGE_CACHE:
        return list(_IMAGE_CACHE[cache_key])

    urls = []

    # 1. Try Google Places API if configured (Highest precision for exact hotels & landmarks)
    try:
        from utils.places_api import get_google_api_key, get_place_photo_url
        api_key = get_google_api_key()
        if api_key:
            g_url = f"https://maps.googleapis.com/maps/api/place/textsearch/json?query={urllib.parse.quote(query_str)}&key={api_key}"
            req = urllib.request.Request(g_url)
            with urllib.request.urlopen(req, timeout=4) as response:
                data = json.loads(response.read().decode())
                if data.get('status') == 'OK' and data.get('results'):
                    photos = data['results'][0].get('photos', [])
                    for i in range(min(limit, len(photos))):
                        photo_ref = photos[i].get('photo_reference')
                        if photo_ref:
                            urls.append(get_place_photo_url(photo_ref, max_width=1200))
                    if urls:
                        _IMAGE_CACHE[cache_key] = urls[:limit]
                        return list(_IMAGE_CACHE[cache_key])
    except Exception:
        pass

    # 2. Try Wikipedia Page Summary FIRST (most exact iconic photo for named landmarks/temples/hotels)
    _fetch_wikipedia_images(query_str, urls, limit)

    # 3. Try Wikimedia Commons File Search for additional angles
    if len(urls) < limit:
        _fetch_commons_images(query_str, urls, limit)

    # 4. Try progressive shorter search if long phrase yielded too few photos
    words = query_str.split()
    if len(words) > 2 and len(urls) < limit:
        sub_query = " ".join(words[:3]) if len(words) >= 3 else " ".join(words[:2])
        _fetch_commons_images(sub_query, urls, limit)

    # 5. Theme-aware curated fallback if external lookups failed / offline
    if not urls:
        urls = _get_themed_fallback(query_str)

    result = urls[:limit]
    _IMAGE_CACHE[cache_key] = result
    return list(result)
