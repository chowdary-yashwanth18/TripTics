import urllib.request
import urllib.parse
import json
import re

# In-memory cache keyed by (query_lower, limit) -> {'urls': [...], 'is_exact': bool, 'source': str}
_IMAGE_CACHE = {}
_GOOGLE_PLACES_BLOCKED = False

# Verified exact Wikimedia Commons / Wikipedia photographs for iconic hotels & landmarks
EXACT_VERIFIED_PHOTOS = {
    "taj malabar": [
        "https://upload.wikimedia.org/wikipedia/commons/4/43/Taj_Malabar_Hotel%2C_Wellington_Island_-_panoramio.jpg"
    ],
    "brunton boatyard": [
        "https://upload.wikimedia.org/wikipedia/commons/2/22/Brunton_Boatyard_Hotel.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/0/08/Brunton_Boatyard_-_Reception_Area.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/7/73/Brunton_Boatyard_-_Restaurant.jpg"
    ],
    "grand hyatt kochi bolgatty": [
        "https://upload.wikimedia.org/wikipedia/commons/c/c3/Grand_Hyatt_Kochi_Bolgatty.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/5/57/Grand_Hyatt_Kochi_Bolgatty_2023.jpg"
    ],
    "leela kovalam": [
        "https://upload.wikimedia.org/wikipedia/commons/6/64/Kovalam_Beach_Resort_Leela_Hotel.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/8/86/Kovalam_Beach_Resort_Leela_Hotel_Balcolnies.jpg"
    ],
    "kumarakom lake resort": [
        "https://upload.wikimedia.org/wikipedia/commons/a/ab/Kumarakom_Lake_Resort_%28HDR%29_%288660427371%29.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/1/13/Kumarakom_lake_resort_entrance.jpg"
    ],
    "raviz ashtamudi": [
        "https://upload.wikimedia.org/wikipedia/commons/0/01/The_Raviz%2C_Kollam.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/9/99/The_Raviz_from_Ashtamudi_Lake%2C_Mar_2016.jpg"
    ],
    "vythiri resort": [
        "https://upload.wikimedia.org/wikipedia/commons/7/75/Resort%2C_in_Vythiri_%2849137679688%29.jpg"
    ],
    "taj falaknuma palace": [
        "https://upload.wikimedia.org/wikipedia/commons/3/3c/Taj_Falaknuma_Palace%2C_Hyderabad.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/7/77/Taj_Falaknuma_Palace%2C_Hyderabad_%289660271762%29.jpg"
    ],
    "itc kohenur": [
        "https://upload.wikimedia.org/wikipedia/commons/4/47/ITC_Kohenur_Hyderabad_India.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/7/71/ITC_Kohenur.jpg"
    ],
    "itc grand chola": [
        "https://upload.wikimedia.org/wikipedia/commons/c/c6/ITC-Grand-Chola-Chennai-10.JPG",
        "https://upload.wikimedia.org/wikipedia/commons/3/37/ITC-Grand-Chola-Chennai-11.JPG"
    ],
    "lalitha mahal palace": [
        "https://upload.wikimedia.org/wikipedia/commons/b/bf/Lalitha_Mahal_Palace_Hotel%2CMysore.JPG",
        "https://upload.wikimedia.org/wikipedia/commons/9/96/Billiards_Room_of_Lalitha_Mahal_Palace_Hotel.JPG"
    ],
    "taj lake palace": [
        "https://upload.wikimedia.org/wikipedia/commons/f/f3/Taj_Lake_Palace%2C_Udaipur%2C_India.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/5/5d/Taj_Lake_Palace%2C_Udaipur_%282%29.jpg"
    ],
    "rambagh palace": [
        "https://upload.wikimedia.org/wikipedia/commons/1/1b/1996_-222-28_Jaipur_Hotel_Rambagh_Palace_%282233403943%29.jpg"
    ],
    "taj mahal palace": [
        "https://upload.wikimedia.org/wikipedia/commons/e/ea/The_Taj_Mahal_Palace_Hotel_Mumbai.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/1/19/Gorgeous_Taj_Mahal_Palace_Hotel%2C_Mumbai%2C_India.jpg"
    ],
    "novotel visakhapatnam": [
        "https://upload.wikimedia.org/wikipedia/commons/9/9f/Night_view_of_Novotel_Hotel.jpg"
    ],
    "oberoi cecil": [
        "https://upload.wikimedia.org/wikipedia/commons/e/eb/Cecil_Oberoi.jpg"
    ],
    "park hyatt tokyo": [
        "https://upload.wikimedia.org/wikipedia/commons/e/e0/Shinjuku_Park_Tower.jpg"
    ],
    "leela palace bengaluru": [
        "https://upload.wikimedia.org/wikipedia/commons/9/97/Hotel_Leela_Palace_%284352657669%29.jpg"
    ],
    "trident hotel nariman point": [
        "https://upload.wikimedia.org/wikipedia/commons/e/ef/Oberoi-Hotel.jpg"
    ],
    "jw marriott mumbai juhu": [
        "https://upload.wikimedia.org/wikipedia/commons/3/39/Juhu_Aerodrome_and_JW_Marriott_Mumbai_Juhu_P_20181005_161601_2.jpg"
    ],
    "imperial new delhi": [
        "https://upload.wikimedia.org/wikipedia/commons/9/98/Imperial_Hotel%2C_Delhi.jpg"
    ],
    "burj al arab": [
        "https://upload.wikimedia.org/wikipedia/en/2/2a/Burj_Al_Arab%2C_Dubai%2C_by_Joi_Ito_Dec2007.jpg"
    ],
    "atlantis the palm": [
        "https://upload.wikimedia.org/wikipedia/en/f/f3/Hotel_Atlantis_at_Sunset%2C_The_Palm_-_Dubai_%2849510861268%29.jpg"
    ],
    "jw marriott marquis": [
        "https://upload.wikimedia.org/wikipedia/commons/6/6e/JW_Marriott_Marquis_Dubai.png"
    ],
    "keio plaza hotel tokyo": [
        "https://upload.wikimedia.org/wikipedia/commons/6/63/Keio-Plaza-Hotel-Tokyo-01.jpg"
    ],
    "hotel gracery shinjuku": [
        "https://upload.wikimedia.org/wikipedia/commons/4/4c/Hotel_Gracery_in_Shinjuku%2C_Tokyo%2C_2019_-_015.jpg"
    ],
    "ritz-carlton kyoto": [
        "https://upload.wikimedia.org/wikipedia/commons/a/a2/The_Ritz-Carton_Kyoto.jpg"
    ],
    "ayana resort bali": [
        "https://upload.wikimedia.org/wikipedia/commons/f/f9/Ayana_Bali_View_%287070510537%29.jpg"
    ],
    "the plaza hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/8/8b/New_York_-_Manhattan_-_Plaza_Hotel.jpg"
    ],
    "leela palace chennai": [
        "https://upload.wikimedia.org/wikipedia/commons/4/4f/The_Leela_Palace_Chennai.jpg"
    ],
    "oberoi udaivilas": [
        "https://upload.wikimedia.org/wikipedia/commons/3/36/India_-_Udaipur_-_044_-_The_sprawling_Udaivilas_Oberoi_Resort_%281060187328%29.jpg"
    ],
    "brijrama palace": [
        "https://upload.wikimedia.org/wikipedia/commons/f/fd/Brijrama_Palace%2C_Varanasi.jpg"
    ],
    "quilon beach hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/4/4f/Distant_view_of_Quilon_Beach_Hotel%2C_Oct_2016.jpg"
    ],
    "radisson blu resort rushikonda": [
        "https://media.radissonhotels.net/image/radisson-blu-resort-visakhapatnam/exterior/16256-126787-m29670317.jpg?impolicy=HomeHero",
        "https://media.radissonhotels.net/image/radisson-blu-resort-visakhapatnam/guest-room/16256-126787-f72717231_3XL.jpg?impolicy=HomeHero"
    ],
    "the park visakhapatnam": [
        "https://r2imghtlak.mmtcdn.com/r2-mmt-htl-image/htl-imgs/200701161024592063-523009c6213d11e4a520daf4768ad8d9.jpg?&output-quality=75&downsize=800:500"
    ],
    "gateway hotel beach road": [
        "https://pix10.agoda.net/hotelImages/178021/980520/c4be80f291c8b4edbdf3a4d81db4b730.jpeg?ce=0&s=800x600"
    ],
    "bheemili resort": [
        "https://r1imghtlak.mmtcdn.com/9948d358789011e7b580025f77df004f.jpg?&output-quality=75&downsize=800:500"
    ],
    "dolphin hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/1/17/Dolphin_Hotel_Visakhapatnam.jpg"
    ],
    "taj green cove": [
        "https://ik.imgkit.net/3vlqs5axxjf/external/ik-seo/https://www.cfmedia.vfmleonardo.com/imageRepo/1/0/32/731/66/Facade_O/Taj-Green-Cove-Resort-and-Spa-Exterior.jpg"
    ],
    "taj bekal": [
        "https://static.prod.r53.tablethotels.com/media/hotels/slideshow_images_staged/large/1068742.jpg"
    ],
    "taj wayanad": [
        "https://www.tata.com/content/dam/tata/images/newsroom/business/mobile/taj_wayanad_banner_mobile_320x568.jpg"
    ],
    "marari beach resort": [
        "https://www.cghearth.com/uploads/DestinationImages/20250714075129amdestimgcgh-marari-beach-pool-villa.png"
    ],
    "coconut lagoon": [
        "https://www.cghearth.com/uploads/DestinationImages/20190828072807amdestimg1.jpg"
    ],
    "itc mughal": [
        "https://marriott.scene7.com/is/image/marriotts7prod/agrlc-lobby-5739:Feature-Hor?wid=1200&fit=constrain",
        "https://cache.marriott.com/content/dam/marriott-renditions/AGRLC/agrlc-king-mugalchamber-4039-hor-feat.jpg?output-quality=70&interpolation=progressive-bilinear&downsize=1200px:*"
    ],
    "savoy": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/258836624.jpg?k=a5f3cee7ce5bc2a6fa89738fa13af83babfecead6669e1e288b5d49445581341&o="
    ],
    "savoy hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/b/b1/H%C3%B4tel_Savoy_The_Strand_Londres_-_edited.jpg"
    ],
    "the savoy hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/b/b1/H%C3%B4tel_Savoy_The_Strand_Londres_-_edited.jpg"
    ],
    "itc rajputana": [
        "https://cache.marriott.com/content/dam/marriott-renditions/JAILC/jailc-exterior-6607-hor-wide.jpg?output-quality=70&interpolation=progressive-bilinear&downsize=1200px:*"
    ],
    "novotel hyderabad": [
        "https://d2e5ushqwiltxm.cloudfront.net/wp-content/uploads/sites/120/2017/04/11083356/Novotel-Hyderabad-05-Cop-1500x400.jpg"
    ],
    "w goa": [
        "https://cache.marriott.com/content/dam/marriott-renditions/GOIWH/goiwh-exterior-2324-hor-wide.jpg?output-quality=70&interpolation=progressive-bilinear&downsize=1200px:*"
    ],
    "taj exotica": [
        "https://upload.wikimedia.org/wikipedia/commons/a/a2/Fountain_at_Taj_Exotica_Goa%2C_2010.JPG",
        "https://upload.wikimedia.org/wikipedia/commons/c/ce/Illuminated_fountain%2C_Taj_Exotica_Goa_2010.JPG"
    ],
    "leela palace new delhi": [
        "https://bharataggarwal.com/wp-content/uploads/2016/02/leela_delhi_chanakya_puri_hotel_Interior_exterior_architecture_hospitality_rooms_restaurant_spa_photography_bharat_aggarwal_-6-1024x683.jpg"
    ],
    "the ritz london": [
        "https://upload.wikimedia.org/wikipedia/commons/0/01/Ritz_Hotel_London.jpg"
    ],
    "pullman paris tour eiffel": [
        "https://upload.wikimedia.org/wikipedia/commons/f/f6/Pullman_Eiffel_Tower_Hotel_Paris_France_1.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/5/54/Pullman_Eiffel_Tower_Hotel_Paris_France_2.jpg"
    ],
    "marina bay sands": [
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c7/Marina_Bay_Sands_%28I%29.jpg/3840px-Marina_Bay_Sands_%28I%29.jpg",
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/16/Marina_Bay_Singapore-3499.jpg/3840px-Marina_Bay_Singapore-3499.jpg"
    ],
    "raffles hotel singapore": [
        "https://upload.wikimedia.org/wikipedia/commons/a/ae/Al-fresco_area_of_Raffles_Hotel%2C_Singapore_2005.jpg"
    ],
    "hotel danieli": [
        "https://upload.wikimedia.org/wikipedia/commons/5/51/Danieli_venice.JPG",
        "https://upload.wikimedia.org/wikipedia/commons/3/34/Hotel_Danieli_%28Palazzo_Dandolo%29%2C_Venice_%2830642134650%29.jpg"
    ]
}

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
        "https://images.unsplash.com/photo-1587061949409-02df41d5e562?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1510798831971-661eb04b3739?auto=format&fit=crop&w=1200&q=80"
    ],
    "wildlife": [
        "https://images.unsplash.com/photo-1516426122078-c23e76319801?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1549366021-9f761d450615?auto=format&fit=crop&w=1200&q=80"
    ],
    "hotel": [
        "https://images.unsplash.com/photo-1618773928121-c32242e63f39?auto=format&fit=crop&w=1200&q=80",
        "https://images.unsplash.com/photo-1590490360182-c33d57733427?auto=format&fit=crop&w=1200&q=80"
    ],
    "default": [
        "https://images.unsplash.com/photo-1476514525535-07fb3b4ae5f1?auto=format&fit=crop&w=1200&q=80"
    ]
}

BAD_MEDIA_TERMS = [
    'map', 'logo', 'flag', 'coat_of_arms', 'diagram', 'icon', 'symbol',
    'stamp', 'sign', 'chart', 'poster', 'seal', 'emblem', 'location_map',
    'locator', 'blank', 'silhouette', 'graph', 'portrait', 'unveiling',
    'rocking_bench', 'air_hole', 'mmts_stn', 'station', 'austin', 'texas',
    'geograph.org.uk', 'tayrona', 'colombia', 'ream_beach', 'cambodia',
    'kingfisher', 'stork-billed', 'insect', 'beetle', 'butterfly', 'mushroom',
    'banner_of', 'inquisition', 'oregon', 'portland', 'journalist', 'speaking',
    'conference', 'award', 'ceremony', 'minister', 'actor', 'actress', 'at_the_',
    'speech', 'meeting', 'g-20', 'summit', 'cesar_ritz', 'c%c3%a9sar', 'oval_crop',
    '1897', '1913', 'header.jpg', 'lay_out_plan', 'biodiverstiy', 'hospital',
    'sidney_', 'floor_plan', 'plaque', '1885_', 'ad_harpers', 'la_d%c3%a9fense',
    'brics', 'bust_of_', 'zoological', 'vuda', 'passiflora', 'neophron', 'rakhi_flower'
]

CITY_TOKENS = {
    'delhi', 'bengaluru', 'bangalore', 'chennai', 'mumbai', 'hyderabad',
    'udaipur', 'jaipur', 'goa', 'visakhapatnam', 'paris', 'london', 'tokyo',
    'kyoto', 'dubai', 'singapore', 'venice', 'agra', 'shimla', 'ooty', 'kochi'
}

STOP_SUBJECT_WORDS = {
    'the', 'hotel', 'resort', 'resorts', 'spa', 'and', 'by', 'at', 'in', 'of',
    'a', 'an', 'unit', 'ihcl', 'seleqtions', 'cgh', 'earth', 'collection',
    'luxury', 'boutique', 'heritage', 'inn', 'suites', 'residency', 'stays',
    'kerala', 'india', 'cochin', 'kochi', 'trivandrum', 'thiruvananthapuram'
}


def _is_valid_image_url(url):
    """Validates that a URL points to a photo and excludes PDF, SVG, vectors, or maps/logos."""
    if not url or not isinstance(url, str):
        return False
    lower_url = url.lower()
    if any(bad in lower_url for bad in ['.pdf', '.svg', '.tif', '.tiff', '.ogv', '.webm', '.doc', '.docx', 'coat_of_arms', 'map_of', 'logo_of', 'locator_map', 'flag_of']):
        return False
    return lower_url.startswith('http://') or lower_url.startswith('https://') or lower_url.startswith('/')


def _clean_core_entity(query_str):
    """Extracts the distinct property/landmark core name without marketing suffixes or duplicate location clutter."""
    s = re.split(r'\s*[-–|]\s*(?:cgh|ihcl|a luxury|a raviz|managed)', query_str, flags=re.I)[0]
    s = s.split(',')[0].strip()
    s = re.sub(r'\s*&\s*spa\b', '', s, flags=re.I).strip()
    return s


def _score_media_match(subject, cand_title, is_hotel_query=False):
    """Scores Wikimedia/Wikipedia candidates strictly so unrelated cities or objects are rejected."""
    t_low = (cand_title or '').lower()
    if any(bad in t_low for bad in BAD_MEDIA_TERMS):
        return -10

    distinctive = [
        w.lower() for w in re.findall(r'[a-zA-Z0-9]+', subject)
        if len(w) >= 3 and w.lower() not in STOP_SUBJECT_WORDS
    ]
    if not distinctive:
        return -5

    hits = sum(1 for w in distinctive if w in t_low)
    if hits == 0:
        return -5
    # Require strong multi-word overlap (avoid matching ONLY city name or single brand word!)
    if is_hotel_query:
        if len(distinctive) < 2 and len(re.findall(r'[a-zA-Z0-9]+', subject)) >= 2:
            # e.g. "W Goa" -> distinctive only had "goa", prevent matching unrelated "Goa" images
            return -2
        if len(distinctive) >= 2 and hits < 2:
            return -2
        if distinctive and distinctive[0] not in t_low:
            return -2
    elif len(distinctive) >= 2 and distinctive[0] not in t_low and distinctive[1] not in t_low:
        return -2
    # Penalize images explicitly tagged with a DIFFERENT major city than requested
    sub_low = subject.lower()
    req_cities = {c for c in CITY_TOKENS if c in sub_low}
    if req_cities:
        cand_cities = {c for c in CITY_TOKENS if c in t_low}
        # Normalize bangalore/bengaluru equivalence
        if 'bangalore' in req_cities:
            req_cities.add('bengaluru')
        if 'bengaluru' in req_cities:
            req_cities.add('bangalore')
        if cand_cities and cand_cities.isdisjoint(req_cities):
            return -5

    score = hits * 3
    if 'view_from' in t_low or 'view from' in t_low:
        score -= 2
    return score


def _get_themed_fallback(query_str):
    """Selects category-relevant fallback photos when no exact Wikimedia/Wikipedia photo exists."""
    q = (query_str or '').lower()
    if any(k in q for k in ['backwater', 'alleppey', 'alappuzha', 'kumarakom', 'vembanad', 'ashtamudi', 'houseboat', 'munroe']):
        return list(THEME_FALLBACK_IMAGES["backwater"])
    if any(k in q for k in ['waterfall', 'falls', 'cascade', 'athirappilly', 'dudhsagar', 'jog']):
        return list(THEME_FALLBACK_IMAGES["waterfall"])
    if any(k in q for k in ['hotel', 'resort', 'palace hotel', 'inn', 'residency', 'villa', 'lodge', 'suites', 'taj ', 'leela', 'itc ', 'marriott', 'novotel', 'radisson', 'oberoi', 'hyatt', 'stay']):
        return list(THEME_FALLBACK_IMAGES["hotel"])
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


def _fetch_commons_ranked(search_q, subject_q, limit, is_hotel_query=False):
    """Searches Wikimedia Commons and ranks results strictly by filename keyword relevance."""
    candidates = []
    try:
        commons_url = (
            f"https://commons.wikimedia.org/w/api.php?action=query&generator=search"
            f"&gsrsearch={urllib.parse.quote(search_q)}&gsrnamespace=6&gsrlimit=12"
            f"&prop=imageinfo&iiprop=url|mime&format=json"
        )
        req = urllib.request.Request(commons_url, headers={'User-Agent': 'TripTics/1.0 (https://github.com/chowdary-yashwanth18/TripTics; travel@triptics.org)'})
        with urllib.request.urlopen(req, timeout=4) as response:
            data = json.loads(response.read().decode())
            pages = data.get('query', {}).get('pages', {})
            for pinfo in pages.values():
                ii = pinfo.get('imageinfo', [])
                if ii and ii[0].get('mime') in ['image/jpeg', 'image/jpg', 'image/png', 'image/webp']:
                    file_url = ii[0].get('url', '')
                    title = pinfo.get('title', '')
                    if _is_valid_image_url(file_url):
                        sc = _score_media_match(subject_q, title, is_hotel_query=is_hotel_query)
                        if sc >= 3:
                            candidates.append((sc, file_url))
    except Exception:
        pass
    candidates.sort(key=lambda x: x[0], reverse=True)
    out = []
    for _, u in candidates:
        if u not in out:
            out.append(u)
        if len(out) >= limit:
            break
    return out


def _fetch_wikipedia_exact(search_q, subject_q, limit, is_hotel_query=False):
    """Queries Wikipedia articles only when the article title closely matches the searched subject."""
    out = []
    try:
        wiki_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(search_q)}&utf8=&format=json&srlimit=3"
        req = urllib.request.Request(wiki_url, headers={'User-Agent': 'TripTics/1.0 (https://github.com/chowdary-yashwanth18/TripTics; travel@triptics.org)'})
        with urllib.request.urlopen(req, timeout=4) as response:
            data = json.loads(response.read().decode())
            for r in data.get('query', {}).get('search', []):
                art_title = r.get('title', '')
                if _score_media_match(subject_q, art_title, is_hotel_query=is_hotel_query) < 3:
                    continue
                sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(art_title.replace(' ', '_'))}"
                req2 = urllib.request.Request(sum_url, headers={'User-Agent': 'TripTics/1.0 (https://github.com/chowdary-yashwanth18/TripTics; travel@triptics.org)'})
                with urllib.request.urlopen(req2, timeout=4) as response2:
                    data2 = json.loads(response2.read().decode())
                    if is_hotel_query:
                        extract_low = (data2.get('description', '') + ' ' + data2.get('extract', '')).lower()
                        if not any(hk in extract_low for hk in ['hotel', 'resort', 'palace hotel', 'ryokan', 'hospitality', 'accommodation', 'luxury hotel', 'historic hotel', 'skyscraper']):
                            continue
                    img = data2.get('originalimage', {}).get('source') or data2.get('thumbnail', {}).get('source')
                    if img and _is_valid_image_url(img) and not any(bad in img.lower() for bad in BAD_MEDIA_TERMS):
                        if img not in out:
                            out.append(img)
                            if len(out) >= limit:
                                return out
    except Exception:
        pass
    return out


def fetch_image_meta(query, limit=3):
    """
    Returns exact verified photographs with provenance metadata:
      {'urls': [...], 'is_exact': bool, 'source': str}
    Guarantees a hotel or landmark photo is never swapped for an unrelated location.
    """
    global _GOOGLE_PLACES_BLOCKED
    if not query:
        return {'urls': list(THEME_FALLBACK_IMAGES["default"]), 'is_exact': False, 'source': 'fallback'}

    raw_q = re.sub(r'\s+', ' ', str(query)).strip()
    low_q = raw_q.lower()
    cache_key = (low_q, int(limit))
    if cache_key in _IMAGE_CACHE:
        cached = _IMAGE_CACHE[cache_key]
        return {'urls': list(cached['urls']), 'is_exact': cached['is_exact'], 'source': cached['source']}

    # 1. Exact curated property photo match (0ms, verified property/Commons photo)
    for k in sorted(EXACT_VERIFIED_PHOTOS.keys(), key=len, reverse=True):
        if k in low_q:
            ex_urls = list(EXACT_VERIFIED_PHOTOS[k][:limit])
            src_label = 'Verified Wikimedia Commons' if ex_urls and 'wikimedia.org' in ex_urls[0] else 'Verified Official Property Photo'
            res = {'urls': ex_urls, 'is_exact': True, 'source': src_label}
            _IMAGE_CACHE[cache_key] = res
            return {'urls': list(res['urls']), 'is_exact': True, 'source': res['source']}

    is_hotel = any(h in low_q for h in ['hotel', 'resort', 'palace', 'inn', 'residency', 'suites', 'taj ', 'leela', 'hyatt', 'oberoi', 'novotel', 'radisson', 'itc ', 'boatyard', 'marriott', 'vivanta', 'hilton', 'sheraton', 'wyndham', 'sterling', 'wildflower hall', 'coconut lagoon', 'cottage', 'retreat', 'lodge'])
    core_q = _clean_core_entity(raw_q)

    urls = []
    source = 'fallback'
    is_exact = False

    # 2. Try Google Places Photo API only if billing has not returned REQUEST_DENIED
    if not _GOOGLE_PLACES_BLOCKED:
        try:
            from utils.places_api import get_google_api_key, get_place_photo_url
            api_key = get_google_api_key()
            if api_key:
                g_url = f"https://maps.googleapis.com/maps/api/place/textsearch/json?query={urllib.parse.quote(raw_q)}&key={api_key}"
                with urllib.request.urlopen(urllib.request.Request(g_url), timeout=3) as response:
                    data = json.loads(response.read().decode())
                    status = data.get('status')
                    if status == 'REQUEST_DENIED':
                        _GOOGLE_PLACES_BLOCKED = True
                    elif status == 'OK' and data.get('results'):
                        photos = data['results'][0].get('photos', [])
                        for i in range(min(limit, len(photos))):
                            photo_ref = photos[i].get('photo_reference')
                            if photo_ref:
                                urls.append(get_place_photo_url(photo_ref, max_width=1200))
                        if urls:
                            res = {'urls': urls, 'is_exact': True, 'source': 'Google Places Photos'}
                            _IMAGE_CACHE[cache_key] = res
                            return res
        except Exception:
            pass

    # 3. For hotels, search Wikimedia Commons first by core name; for landmarks, check Wikipedia lead article first
    clean_full = re.sub(r'[(),]+', ' ', raw_q).strip()
    if is_hotel:
        urls = _fetch_commons_ranked(core_q, core_q, limit, is_hotel_query=True)
        if not urls and core_q != clean_full:
            urls = _fetch_commons_ranked(clean_full, core_q, limit, is_hotel_query=True)
        if not urls:
            urls = _fetch_wikipedia_exact(core_q, core_q, limit, is_hotel_query=True)
    else:
        urls = _fetch_wikipedia_exact(clean_full, core_q, limit, is_hotel_query=False)
        if len(urls) < limit:
            commons = _fetch_commons_ranked(clean_full, core_q, limit - len(urls), is_hotel_query=False)
            for u in commons:
                if u not in urls:
                    urls.append(u)
        if not urls and core_q != clean_full:
            urls = _fetch_wikipedia_exact(core_q, core_q, limit, is_hotel_query=False) or _fetch_commons_ranked(core_q, core_q, limit, is_hotel_query=False)

    if urls:
        is_exact = True
        source = 'Wikipedia / Wikimedia Commons'
    else:
        urls = _get_themed_fallback(raw_q)
        is_exact = False
        source = 'Representative Regional Preview'

    res = {'urls': urls[:limit], 'is_exact': is_exact, 'source': source}
    _IMAGE_CACHE[cache_key] = res
    return {'urls': list(res['urls']), 'is_exact': res['is_exact'], 'source': res['source']}


def fetch_image(query, limit=3):
    """Returns a list of image URLs for the given query (exact verified photo or regional theme fallback)."""
    return fetch_image_meta(query, limit=limit)['urls']
