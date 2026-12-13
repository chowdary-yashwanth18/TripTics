import urllib.request
import urllib.parse
import json
import os
import re

# In-memory + persistent JSON verified photo cache keyed by normalized query -> {'urls': [...], 'is_exact': bool, 'source': str}
_IMAGE_CACHE = {}
_DISK_VERIFIED_CACHE = None
_GOOGLE_PLACES_BLOCKED = False

def _load_disk_cache():
    global _DISK_VERIFIED_CACHE
    if _DISK_VERIFIED_CACHE is not None:
        return _DISK_VERIFIED_CACHE
    _DISK_VERIFIED_CACHE = {}
    cache_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'verified_photos_cache.json')
    if os.path.exists(cache_path):
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    _DISK_VERIFIED_CACHE = data
        except Exception:
            pass
    return _DISK_VERIFIED_CACHE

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
    ],
    "punnamada resort": [
        "https://www.punnamada.com/assets/img/gallery/1726141984.jpg"
    ],
    "sterling lake palace": [
        "https://www.sterlingholidays.com/resorts/herobanner/may2024/lake-palace-alleppey.jpg"
    ],
    "ramada by wyndham alleppey": [
        "https://ramadaalleppey.com/uploads/gallery_image/3871912junior-suite-1.jpg"
    ],
    "forte kochi": [
        "https://fortekochi.in/images/gallery/big/view-of-the-hotel-from-princess-street.jpg"
    ],
    "banasura hill resort": [
        "https://www.banasura.com/img/image-gallery/rooms/Earth%20rooms/Earth-rooms_img4.jpg"
    ],
    "sharoy resort": [
        "https://www.sharoyresort.com/images/albums/01.jpeg"
    ],
    "spice village thekkady": [
        "https://r1imghtlak.mmtcdn.com/0ffda39c4d5b11ea97250242ac110009.jpeg"
    ],
    "gateway varkala": [
        "https://cdn.sanity.io/images/ocl5w36p/ihcl_prod/d0b36a455d14b58d128207205df31a9df6b9cb39-800x438.jpg?w=980"
    ],
    "taj kumarakom": [
        "https://pix10.agoda.net/hotelImages/43858/0/aaa180db8445228114e4c4ce4af7a7c0.jpeg?ce=3&s=800x600"
    ],
    "fortune select grand ridge": [
        "https://www.itchotels.com/content/dam/itchotels/in/umbrella/fortune/hotels/fortuneselectgrandridge-tirupati/image/overview-landing-page/headmast/d/lobby.jpg"
    ],
    "marasa sarovar premiere": [
        "https://r1imghtlak.mmtcdn.com/8204997c585c11eea8870a58a9feac02.jpg"
    ],
    "minerva grand tirupati": [
        "https://minervahotels.in/wp-content/uploads/2023/08/tirupati-main-banner-scaled.webp"
    ],
    "golkonda hotel": [
        "https://pix10.agoda.net/hotelImages/110363/0/61592688f88d670ea4c83b87f4fed186.jpeg"
    ],
    "hyatt regency trivandrum": [
        "https://pix8.agoda.net/hotelImages/36386254/0/61cffa8bcc39b454b7624630d5f90391.jpg"
    ],
    "hilton garden inn trivandrum": [
        "https://pix10.agoda.net/hotelImages/546178/0/242fd6a1d40f7417a50da15b03181fdf.jpeg"
    ],
    "lalit resort & spa bekal": [
        "https://www.thelalit.com/wp-content/uploads/2020/12/Weddings-The-Lalit-Bekal.jpg"
    ],
    "vivanta thiruvananthapuram": [
        "https://cdn.sanity.io/images/ocl5w36p/ihcl_prod/218b18b7cac6954b993db4fe9e53904584ac72e2-1856x638.jpg"
    ],
    "blanket hotel": [
        "https://www.blanketmunnar.com/images/room-camellia-slider.jpg"
    ],
    "tea county munnar": [
        "https://www.ktdc.com/photo-gallery/large/tea-county/1.jpg"
    ],
    "sterling ooty fern hill": [
        "https://www.sterlingholidays.com/resorts/herobanner/may2024/ooty-fern-hill.jpg"
    ],
    "evolve back coorg": [
        "https://assets.simplotel.com/simplotel/image/upload/x_0,y_84,w_900,h_507,r_0,c_crop/q_95,w_900,dpr_1,f_auto,fl_progressive,c_limit/evolve-back/home_coorg_banner_1_of_1_mparui_wrvc0d"
    ],
    "evolve back kamalapura": [
        "https://assets.simplotel.com/simplotel/image/upload/w_5000,h_2812/x_0,y_0,w_5000,h_2812,r_0,c_crop/q_95,w_900,dpr_1,f_auto,fl_progressive,c_limit/evolve-back-hampi/aerial-hampi-ruins"
    ],
    "oberoi bengaluru": [
        "https://pix10.agoda.net/hotelImages/8898/0/9dac50bebd3f39b734d538cfb745ab5d.jpeg"
    ],
    "radisson blu atria": [
        "https://pix10.agoda.net/hotelImages/1785304/0/63757aaa5807b18c739139ee98b79fcf.jpeg"
    ],
    "taj fisherman's cove": [
        "https://pix10.agoda.net/hotelImages/43739/0/9563148e6179fa7aef3e9424e217c15a.jpeg"
    ],
    "taj ganges varanasi": [
        "https://cdn.sanity.io/images/ocl5w36p/ihcl_prod/27f5c9b880af2bea09cd7c01c4fb0ddc0237cac6-1280x1760.jpg"
    ],
    "hoshinoya tokyo": [
        "https://media.hoshinoresorts.com/image/authenticated/s--OxC6YO2t--/c_fill,g_auto,h_600/f_auto,q_auto/v1695790458/tokyo_feature_1-3_pzqnac.jpg"
    ],
    "padma resort ubud": [
        "https://cdn.webhotelier.net/photos/w=1920/padmaubud/L532326.jpg"
    ],
    "w bali seminyak": [
        "https://marriott.scene7.com/is/image/marriotts7prod/wh-dpswh-birdeye-shot-wet-deck-13517:Feature-Hor?wid=1200&fit=constrain"
    ],
    "hyatt regency ahmedabad": [
        "https://assets.hyatt.com/content/dam/hyatt/hyattdam/images/2022/12/13/0117/AMDHR-P0281-Exterior-Nighttime-View.jpg/AMDHR-P0281-Exterior-Nighttime-View.16x9.jpg"
    ],
    "courtyard by marriott ahmedabad": [
        "https://images.trvl-media.com/lodging/4000000/3020000/3010600/3010597/f9706087.jpg?impolicy=resizecrop&rw=800&rh=575&ra=fill"
    ],
    "rann utsav": [
        "https://www.rannutsav.com/assets/front/gallerynew/Gallery_New_%20(1).jpg"
    ],
    "niraamaya retreats cardamom": [
        "https://niraamaya.com/wp-content/uploads/2025/02/01_Mountain-View-Cottages-min.jpg"
    ],
    "elixir cliff": [
        "https://elixircliff.com/videos/ElixirCliff_Video_Website_2-poster-00001.jpg"
    ],
    "fragrant nature backwater": [
        "https://assets.simplotel.com/simplotel/image/upload/x_0,y_0,w_1111,h_625,r_0,c_crop/q_80,w_900,dpr_1,f_auto,fl_progressive,c_limit/fragrant-nature-kollam/2_17ba49b6.png"
    ],
    "uday samudra": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/526904646.jpg?k=3f15578743cf53996f44f7afe7444c3e87a75601f5057dd2ba4eb13d3bc5f12c&o="
    ],
    "hyatt regency thrissur": [
        "https://assets.hyatt.com/content/dam/hyatt/hyattdam/images/2020/01/23/1144/Hyatt-Regency-Thrissur-P003-Facade-Evening.jpg/Hyatt-Regency-Thrissur-P003-Facade-Evening.16x9.jpg"
    ],
    "raviz kadavu": [
        "https://www.theraviz.com/wp-content/uploads/2025/02/kadavu-tile-1-1300x731.jpg"
    ],
    "sterling guruvayur": [
        "https://ik.imagekit.io/hotelzifyprod/Exterior_Day_V2_364407c6-45db-4c8a-b224-bb08ac06a9b9.jpg"
    ],
    "mascot beach resort": [
        "https://content.jdmagicbox.com/comp/kannur/15/9999pmulblrstd2000015/catalogue/mascot-beach-resort-burnacherry-kannur-hotels-zhobxvr.jpg"
    ],
    "rainforest resort athirappilly": [
        "https://pix10.agoda.net/hotelImages/301944/0/2b07ccb4249b706d5aa28e165e7b9390.jpeg"
    ],
    "heritage resort hampi": [
        "https://api.blessingsonthenet.com/uploads/hotels/7907223289fd67bf70098053fc48ed49-1689612503553-Heritage%20Resort%20Hampi.jpg"
    ],
    "whispering palms": [
        "https://pix10.agoda.net/hotelImages/43807/0/097d229243d43ab18c3c230eeed58f83.jpeg"
    ],
    "sinclairs retreat ooty": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/27766481.jpg?k=00ba1607c6a42b3f1597b098b3b85bc196ea2fed8ab2ceb0bf5d55eaa946f957&o="
    ],
    "radisson blu plaza": [
        "https://media.radissonhotels.net/image/radisson-blu-plaza-hotel-mysore/exterior/16256-114090-f65761931_4K.jpg"
    ],
    "wildflower hall": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/49282847.jpg?k=fc23591b72c0de580800534c1f3dcb032d6485ab04d1a6c5680622f2fc6cfb2f&o="
    ],
    "himalayan resort": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/578766469.jpg?k=72146c65ad58346f7bdd3ead3192402d243325547bc487e38e72026c9f34dda5&o="
    ],
    "span resort": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/122481230.jpg?k=ae35f607aaaa1481fb8caacff4ec8d4b4bc6776b9cccc1e32f6df6bd7781f30a&o="
    ],
    "pearl palace heritage": [
        "https://cf.bstatic.com/xdata/images/hotel/max1024x768/940081000.jpg?k=249466286bc5d9c56d1bf0b1b4cd9de4bb33764330ce95e5aa5a163915b110d6&o="
    ],
    "zostel goa": [
        "https://proxy.cdn.zostel.com/zostel/gallery/images/H-U2EsB7Tkmly6RJyNZJXw/zostel-goa-morjim-20230208042144.jpg"
    ],
    "zostel jaipur": [
        "https://r1imghtlak.mmtcdn.com/6134d543-5d18-4d45-a6c9-fa5c88242356.png"
    ],
    "fragrant nature munnar": [
        "https://ak-d.tripcdn.com/images/0581a12000ssqckbt7573.jpg"
    ],
    "woods resort maredumilli": [
        "https://images.jdmagicbox.com/v2/comp/east-godavari/p5/9999px883.x883.191219125146.s7p5/catalogue/wood-resort-maredumilli-east-godavari-resorts-bsz5llztr1.jpg"
    ],
    "river bay resort": [
        "https://content.jdmagicbox.com/comp/rajahmundry/n1/9999px883.x883.150918160747.d9n1/catalogue/river-bay-hotels-and-resort-godavari-bund-rajahmundry-hotels-sqhuro3.jpg"
    ],
    "shelton hotel rajahmundry": [
        "https://r1imghtlak.mmtcdn.com/44132a06-bd92-4479-a2e5-97a2425b5b34.jpg"
    ],
    "manjeera sarovar": [
        "https://r2imghtlak.mmtcdn.com/r2-mmt-htl-image/htl-imgs/202104211401108642-8bc0013e33e811edbfc10a58a9feac02.jpg"
    ],
    "araku haritha hill resort": [
        "https://cdn.yatradham.org/media/roomtypes/27288/unnamed_2__94.jpg"
    ],
    "arlo midtown": [
        "https://images.squarespace-cdn.com/content/v1/5ef36a1b8390b120c83052c3/a3fe4f32-417d-49f8-a55d-19d66f067d31/ArloMidtown-9.jpg"
    ],
    "ryokan gion sano": [
        "https://aw-d.tripcdn.com/images/0225o12000k7fr8zaC91E.jpg"
    ],
    "joys palace thrissur": [
        "https://content.jdmagicbox.com/comp/thrissur/a7/9999px487.x487.120604133225.z1a7/catalogue/hotel-joys-palace-thrissur-railway-station-thrissur-hotels-1g1c4pq.jpeg"
    ],
    "novotel vijayawada": [
        "https://r1imghtlak.mmtcdn.com/7bbcc9e497d211e9bb490242ac110002.jpg"
    ],
    "vivanta vijayawada": [
        "https://ak-d.tripcdn.com/images/0226z12000q7lo2ehA5CE.jpg"
    ],
    "the carlton kodaikanal": [
        "https://www.carlton-kodaikanal.com/images/homepage/image/Homepage1.webp"
    ],
    "heritage madurai": [
        "https://cdn.mahlatini.com/_2400x1350_crop_center-center_none/Heritage-Madurai-hero-1.jpg"
    ],
    "taj rishikesh": [
        "https://cdn.sanity.io/images/ocl5w36p/ihcl_prod/d4057763ba9a2381a3979c6ab9977fb787ff0272-1280x1760.jpg"
    ],
    "mayfair darjeeling": [
        "https://upload.wikimedia.org/wikipedia/commons/8/84/Mayfair_Hotel%2C_Darjeeling%2C_West_Bengal%2C_India.jpg"
    ],
    "mayfair spa resort & casino gangtok": [
        "https://assets.simplotel.com/simplotel/image/upload/x_59,y_0,w_3990,h_2244,r_0,c_crop/q_80,w_900,dpr_1,f_auto,fl_progressive,c_limit/mayfair-spa-resort-casino-gangtok/G4_my5gly"
    ],
    "taj swarna amritsar": [
        "https://cdn.sanity.io/images/ocl5w36p/ihcl_prod/bdb956e2826da5a30ce7cd1bd5c0f9f316daef4b-1280x1760.jpg"
    ],
    "itc royal bengal": [
        "https://upload.wikimedia.org/wikipedia/commons/9/96/ITC_Royal_Bengal%2C_Kolkata.jpg"
    ],
    "ritz-carlton pune": [
        "https://cache.marriott.com/content/dam/marriott-renditions/PNQRZ/pnqrz-deluxe-queen-5059-hor-wide.jpg"
    ],
    "jw marriott pune": [
        "https://cache.marriott.com/content/dam/marriott-renditions/PNQMC/pnqmc-lobby-6297-hor-wide.jpg"
    ],
    "four seasons bangkok": [
        "https://press.fourseasons.com/content/dam/fourseasons/images/web/BPY/BPY_126_aspect16x9.jpg"
    ],
    "katikies santorini": [
        "https://www.designboom.com/wp-content/uploads/2012/12/02kati.jpg"
    ],
    "gritti palace": [
        "https://travelport.leonardocontentcloud.com/imageRepo/6/0/102/195/539/vcegl-exterior-8521-hor-clsc_S.jpg"
    ],
    "umaid bhawan palace": [
        "https://upload.wikimedia.org/wikipedia/commons/2/23/%22Umaid_Bhawan_Palace%2C_jodhpur%28_Far_View%29.jpg"
    ],
    "bellagio las vegas": [
        "https://upload.wikimedia.org/wikipedia/commons/2/2a/Bellagio_Las_Vegas.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/e/ec/Bellagio_Fountain.jpg"
    ],
    "beverly hills hotel": [
        "https://upload.wikimedia.org/wikipedia/commons/4/42/A_glimpse_of_the_Beverly_Hills_Hotel%2C_Beverly_Hills%2C_California_%2815485394351%29.jpg"
    ],
    "copacabana palace": [
        "https://upload.wikimedia.org/wikipedia/commons/4/43/Belmond_Copacabana_Palace_entrance_at_night%2C_Rio_de_Janeiro%2C_Brazil.jpg"
    ],
    "savoy mussoorie": [
        "https://www.itchotels.com/content/dam/itchotels/in/umbrella/welcomHotel/hotels/welcomhotelthesavoy-mussoorie/gallery/overview/thumbnails/exterior-welcomhotel-the-savoy.png"
    ],
    "naini retreat": [
        "https://r2imghtlak.mmtcdn.com/r2-mmt-htl-image/htl-imgs/200701242047358470-770c8d7cbc7811e6b7db02755708f0b3.jpg"
    ],
    "khyber himalayan resort": [
        "https://r1imghtlak.mmtcdn.com/9c8efff4-80f4-4d51-92cd-130beb8016b1.jpg"
    ],
    "lalit grand palace": [
        "https://www.thelalit.com/wp-content/uploads/2022/05/srinagar1.jpg"
    ],
    "della resorts": [
        "https://r1imghtlak.mmtcdn.com/d0cb647aae6f11e797a60a209fbd0127.jpg"
    ],
    "le meridien mahabaleshwar": [
        "https://cache.marriott.com/content/dam/marriott-renditions/PNQDM/pnqdm-entrance-4326-hor-wide.jpg"
    ],
    "the promenade": [
        "https://images.prismic.io/sarovar/PrucRwrfkrfg8AmK_promenade2.webp"
    ],
    "mayfair heritage puri": [
        "https://assets.simplotel.com/simplotel/image/upload/x_0,y_157,w_3000,h_1688,r_0,c_crop/q_80,w_900,dpr_1,f_auto,fl_progressive,c_limit/mayfair-heritage-puri/grand-entrance.jpg"
    ],
    "swaswara gokarna": [
        "https://upload.wikimedia.org/wikipedia/commons/2/2e/SwaSwara_Gokarna_image.jpg"
    ],
    "serai chikmagalur": [
        "https://assets.simplotel.com/simplotel/image/upload/x_52,y_0,w_666,h_500,r_0,c_crop/q_90,fl_progressive/w_500,f_auto,c_fit/the-serai-chikmagalur/the-residence-facade"
    ],
    "evolve back kabini": [
        "https://assets.simplotel.com/simplotel/image/upload/w_5000,h_2812/x_0,y_0,w_5000,h_2812,r_0,c_crop/q_95,w_900,dpr_1,f_auto,fl_progressive,c_limit/evolve-back-kabini/kabini-reservoir-island-landscape"
    ],
    "haritha grand warangal": [
        "https://rukmini-ct.flixcart.com/w_2048,f_auto,q_auto/ct-hotel-images/places/hotels/cms/4285/4285502/images/image_4285502_1c0baa5f-115d-4064-abcc-52a4e38f7e76.jpeg"
    ],
    "sofitel legend metropole hanoi": [
        "https://historic.cdn.tambourine.com/sofitel-legend-metropole-hanoi/media/heritage-wing-facade-1-resized-6ab6d2658b1b1.jpg"
    ],
    "hotel negresco": [
        "https://mozcp.lenegresco.com/wp-content/uploads/2026/03/Le-Negresco_%C2%A9Gregoire_Gardette-768x1037.jpg"
    ],
    "hotel hassler": [
        "https://www.hotelhasslerroma.com/wp-content/uploads/2026/06/PROFILE-PHOTO.webp"
    ],
    "nizuc resort": [
        "https://www.nizuc.com/wp-content/uploads/2015/06/homepage-background1.jpg"
    ],
    "hotel arts barcelona": [
        "https://marriott.scene7.com/is/image/marriotts7prod/arts-hotel-010:Wide-Hor?wid=1200&fit=constrain"
    ],
    "hotel grande bretagne": [
        "https://marriott.scene7.com/is/image/marriotts7prod/lc-athlc-hotel-building-exte-23349-39245:Wide-Hor?wid=1200&fit=constrain"
    ],
    "badrutt's palace": [
        "https://badruttspalace.com/media/kgiduadc/badrutts-palace-gallery-building-architecture-001-s.jpg?format=webp&v=1dc2d3096e655b0"
    ],
    "one&only cape town": [
        "https://dam.kerzner.com/i/kerzner/OO_CapeTown_Accommodation_MarinaMountainKing_Bedroom_Wide_MountainView_212-072"
    ],
    "marriott mena house": [
        "https://marriott.scene7.com/is/image/marriotts7prod/caimn-grounds-0019:Wide-Hor?wid=1200&fit=constrain"
    ],
    "wonderla amusement park hyderabad": [
        "https://d22pimhl2qmbj7.cloudfront.net/public/Rainbow_Loop_Hero_cb2955546e.jpg"
    ],
    "wonderla hyderabad": [
        "https://d22pimhl2qmbj7.cloudfront.net/public/Rainbow_Loop_Hero_cb2955546e.jpg"
    ],
    "wonderla amusement & water park kochi": [
        "https://upload.wikimedia.org/wikipedia/commons/c/c9/Kochi_wonderla_entrance.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/2/29/Veegaland_full_view.JPG"
    ],
    "wonderla kochi": [
        "https://upload.wikimedia.org/wikipedia/commons/c/c9/Kochi_wonderla_entrance.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/2/29/Veegaland_full_view.JPG"
    ],
    "wonderla bengaluru": [
        "https://upload.wikimedia.org/wikipedia/commons/a/ac/Wonderla%2C_Bangalore.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/c/c0/Wonderla_Bangalore_BNC.jpg"
    ],
    "wonderla bangalore": [
        "https://upload.wikimedia.org/wikipedia/commons/a/ac/Wonderla%2C_Bangalore.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/c/c0/Wonderla_Bangalore_BNC.jpg"
    ],
    "wonderla": [
        "https://d22pimhl2qmbj7.cloudfront.net/public/Rainbow_Loop_Hero_cb2955546e.jpg"
    ],
    "jalavihar": [
        "https://upload.wikimedia.org/wikipedia/commons/0/03/Jalavihar%2C_Necklace_Road_%2C_Hyderabad.jpg"
    ],
    "snow world": [
        "https://upload.wikimedia.org/wikipedia/commons/d/d1/Snowworldhyderabad.png"
    ],
    "ramoji film city": [
        "https://upload.wikimedia.org/wikipedia/commons/5/57/Ramoji_Film_City_Hyderabad.jpg",
        "https://www.holidify.com/images/cmsuploads/compressed/day-tour-bg-new_20220523164637.jpeg"
    ],
    "nehru zoological park": [
        "https://upload.wikimedia.org/wikipedia/commons/3/30/Nehru_Zoological_Park%2C_Hyderabad%2C_Telangana12.jpg"
    ],
    "bannerghatta": [
        "https://upload.wikimedia.org/wikipedia/commons/6/63/Bannerghatta_National_Park_%28Bannerghatta_Biological_Park%29.jpg"
    ],
    "imagicaa": [
        "https://upload.wikimedia.org/wikipedia/commons/3/39/Adlabs_Imagica_2013_%2810364145606%29.jpg"
    ],
    "worlds of wonder": [
        "https://eclindia.com/assets/images/attractions/wow.jpg"
    ],
    "black thunder": [
        "https://upload.wikimedia.org/wikipedia/commons/a/a5/Black_thunder_coimbatore.jpg"
    ],
    "mgm dizzee world": [
        "https://imgstaticcontent.lbb.in/lbbnew/wp-content/uploads/2017/11/02082110/MGMDizeeWorld-f.jpg"
    ],
    "nicco park": [
        "https://upload.wikimedia.org/wikipedia/commons/e/ee/Nicco_Park_8.jpg"
    ],
    "waterbom bali": [
        "https://upload.wikimedia.org/wikipedia/commons/0/04/Cabanas_At_Waterbom_Amusement_Park%2C_Kuta_Bali.JPG"
    ],
    "aquaventure": [
        "https://upload.wikimedia.org/wikipedia/commons/b/b0/Atlantis_Aquapark.JPG"
    ],
    "tokyo disneysea": [
        "https://upload.wikimedia.org/wikipedia/commons/2/26/Tokyo_Disney_Sea.jpg"
    ],
    "disneyland paris": [
        "https://upload.wikimedia.org/wikipedia/commons/2/22/Disneyland_Paris_-_4481390960.jpg"
    ],
    "universal studios singapore": [
        "https://upload.wikimedia.org/wikipedia/commons/9/98/Universal_Studios_Singapore_%285559170576%29.jpg"
    ],
    "wet'njoy": [
        "https://www.lonavala.wetnjoy.in/wp-content/uploads/2024/06/wave-pool.jpg"
    ],
    "wet n joy": [
        "https://www.lonavala.wetnjoy.in/wp-content/uploads/2024/06/wave-pool.jpg"
    ],
    "grs fantasy park": [
        "https://grsfantasypark.com/wp-content/uploads/2023/11/snow-sledge-min.jpg"
    ],
    "aquatica kolkata": [
        "https://www.aquaticaindia.com/wp-content/uploads/2024/04/AQUA-unsmushed.jpg"
    ],
    "aquatica water park": [
        "https://www.aquaticaindia.com/wp-content/uploads/2024/04/AQUA-unsmushed.jpg"
    ],
    "shankus water park": [
        "https://www.shankuswaterpark.com/wp-content/uploads/2024/03/www.ileshshah.com_01541-scaled.jpg"
    ],
    "water kingdom": [
        "https://assets.simplotel.com/simplotel/image/upload/w_5000,h_3338/x_0,y_263,w_5000,h_2812,r_0,c_crop/q_80,w_900,dpr_1,f_auto,fl_progressive,c_limit/essel-world/JS1_8683_z3e4li"
    ],
    "adventure island": [
        "https://content.jdmagicbox.com/v2/comp/mumbai/77/011p125677/catalogue/adventure-island-ltd-metro-walk-mall-rohini-sector-10-delhi-amusement-parks-7jygqly6b4.jpg"
    ],
    "kufri fun world": [
        "https://images.jdmagicbox.com/comp/shimla/g2/0177px177.x177.130514125849.s6g2/catalogue/kufri-fun-world-kufri-shimla-amusement-parks-adx8b.jpg"
    ],
    "safari world": [
        "https://upload.wikimedia.org/wikipedia/commons/0/00/Safari_World.jpg"
    ],
    "wild wadi": [
        "https://upload.wikimedia.org/wikipedia/commons/7/7c/Wild_Wadi_Water_Park_%287576511076%29.jpg"
    ],
    "jawaharlal nehru planetarium": [
        "https://upload.wikimedia.org/wikipedia/commons/c/c4/Jawaharlal_Nehru_Planetarium%2C_Bengaluru.jpg"
    ],
    "namma bengaluru aquarium": [
        "https://upload.wikimedia.org/wikipedia/commons/f/ff/Namma_Bengaluru_Aquarium_%282025%29_114.jpg"
    ],
    "fun world & water world": [
        "https://cdn.funworldblr.com/hero-video-frame.jpg"
    ],
    "fun world bangalore": [
        "https://cdn.funworldblr.com/hero-video-frame.jpg"
    ],
    "lalbagh botanical garden": [
        "https://upload.wikimedia.org/wikipedia/commons/d/d5/Glasshouse_and_fountain_at_lalbagh.jpg"
    ],
    "cubbon park": [
        "https://upload.wikimedia.org/wikipedia/commons/d/d5/Cubbon_Park_W.jpg"
    ],
    "bengaluru palace": [
        "https://upload.wikimedia.org/wikipedia/commons/8/8f/Bangalore_Mysore_Maharaja_Palace.jpg"
    ],
    "bangalore palace": [
        "https://upload.wikimedia.org/wikipedia/commons/8/8f/Bangalore_Mysore_Maharaja_Palace.jpg"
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
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/31/Temple_tanjore.jpg/1920px-Temple_tanjore.jpg",
        "https://images.unsplash.com/photo-1524492412937-b28074a5d7da?auto=format&fit=crop&w=1400&q=85"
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
        "https://images.unsplash.com/photo-1524492412937-b28074a5d7da?auto=format&fit=crop&w=1200&q=80"
    ]
}

BAD_MEDIA_WORDS = (
    'map', 'maps', 'logo', 'flag', 'diagram', 'icon', 'symbol', 'stamp',
    'sign', 'chart', 'poster', 'seal', 'emblem', 'blank', 'graph',
    'hospital', 'station', 'mandal', 'mandals', 'tehsil', 'taluk',
    'erotic', 'zoophilia'
)

BAD_MEDIA_TERMS = [
    'coat_of_arms', 'location_map', 'locator', 'silhouette', 'portrait', 'unveiling',
    'rocking_bench', 'air_hole', 'mmts_stn', 'austin', 'texas',
    'geograph.org.uk', 'tayrona', 'colombia', 'ream_beach', 'cambodia',
    'kingfisher', 'stork-billed', 'insect', 'beetle', 'butterfly', 'mushroom',
    'banner_of', 'inquisition', 'oregon', 'portland', 'journalist', 'speaking',
    'conference', 'award', 'ceremony', 'minister', 'actor', 'actress',
    'speech', 'meeting', 'g-20', 'summit', 'cesar_ritz', 'c%c3%a9sar', 'oval_crop',
    '1897', '1913', 'header.jpg', 'lay_out_plan', 'biodiverstiy',
    'sidney_', 'floor_plan', 'plaque', '1885_', 'ad_harpers', 'la_d%c3%a9fense',
    'brics', 'bust_of_', 'vuda', 'passiflora', 'neophron', 'rakhi_flower',
    'rahasyam', 'postcard', 'nby_', '18th-century', '17th-century', 'film_poster',
    'when_the_big_cat', '-i---i-', 'hanoi_rocks', 'epic_records', 'dimos_thiras',
    'blue,_green', 'chil_sez', 'cardiology_mural', 'jijabai_and_shivaji',
    'collagemontage', 'collage', 'montage', 'pre_2022', 'convocation', 'sapphire_ring'
]

_BAD_MEDIA_WORD_RE = re.compile(r'(?<![a-z])(?:' + '|'.join(BAD_MEDIA_WORDS) + r')(?![a-z])')


def _has_bad_media_term(text):
    """Returns True if text contains noisy/non-photo terms without false-matching inside words like Ramappa or Mandalay."""
    tl = (text or '').lower()
    return any(b in tl for b in BAD_MEDIA_TERMS) or bool(_BAD_MEDIA_WORD_RE.search(tl))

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
    if any(bad in lower_url for bad in ['.pdf', '.svg', '.tif', '.tiff', '.ogv', '.webm', '.doc', '.docx', 'coat_of_arms', 'map_of', 'logo_of', 'locator_map', 'flag_of', 'mandals_', 'constituencies', 'distribution.png', 'inter-linking']):
        return False
    return lower_url.startswith('http://') or lower_url.startswith('https://') or lower_url.startswith('/')


def _clean_core_entity(query_str):
    """Extracts the distinct property/landmark core name without parenthetical notes or marketing suffixes."""
    s = re.split(r'\s*[-–|]\s*(?:cgh|ihcl|a luxury|a raviz|managed)', query_str, flags=re.I)[0]
    s = re.sub(r'\s*\([^)]*\)', '', s).strip()
    s = s.split(',')[0].strip()
    s = re.sub(r'\s*&\s*spa\b', '', s, flags=re.I).strip()
    return s


def _score_media_match(subject, cand_title, is_hotel_query=False):
    """Scores Wikimedia/Wikipedia candidates strictly so unrelated cities or objects are rejected."""
    t_low = (cand_title or '').lower()
    if _has_bad_media_term(t_low):
        return -10
    if 'butterfly' in t_low and 'butterfly' not in subject.lower():
        return -10

    stop_words = STOP_SUBJECT_WORDS if is_hotel_query else {'the', 'and', 'by', 'at', 'in', 'of', 'a', 'an'}
    distinctive = []
    seen_tokens = set()
    for w in re.findall(r'[a-zA-Z0-9]+', subject):
        wl = w.lower()
        if len(wl) >= 3 and wl not in stop_words and wl not in seen_tokens:
            seen_tokens.add(wl)
            distinctive.append(wl)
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
    elif len(distinctive) >= 3 and hits < 2:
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
            f"&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=1920&format=json"
        )
        req = urllib.request.Request(commons_url, headers={'User-Agent': 'TripTics/1.0 (https://github.com/chowdary-yashwanth18/TripTics; travel@triptics.org)'})
        with urllib.request.urlopen(req, timeout=4) as response:
            data = json.loads(response.read().decode())
            pages = data.get('query', {}).get('pages', {})
            for pinfo in pages.values():
                ii = pinfo.get('imageinfo', [])
                if ii and ii[0].get('mime') in ['image/jpeg', 'image/jpg', 'image/png', 'image/webp']:
                    w_px = int(ii[0].get('width') or 0)
                    h_px = int(ii[0].get('height') or 0)
                    if 0 < w_px < 800 or 0 < h_px < 400:
                        continue
                    file_url = re.sub(r'\?utm_source=.*$', '', ii[0].get('thumburl') or ii[0].get('url', ''))
                    title = pinfo.get('title', '')
                    if _is_valid_image_url(file_url):
                        sc = _score_media_match(subject_q, title, is_hotel_query=is_hotel_query)
                        if sc >= 3:
                            candidates.append((sc, w_px, file_url))
    except Exception:
        pass
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = []
    for _, _, u in candidates:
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
                    desc_low = (data2.get('description', '') or '').lower()
                    extract_low = (desc_low + ' ' + (data2.get('extract', '') or '')).lower()
                    if any(bio in desc_low for bio in [
                        'politician', 'prime minister', 'statesman', 'actor', 'actress', 'cricketer',
                        'musician', 'writer', 'poet', 'scientist', 'philosopher', 'monarch', 'emperor',
                        'king of', 'independence activist', 'disambiguation', 'film', 'movie', 'novel',
                        'album', 'song', 'television series', 'video game', 'fictional character',
                        'superhero', 'comic book', 'soundtrack'
                    ]):
                        continue
                    if not any(u in subject_q.lower() for u in ['university', 'college', 'school', 'institute']):
                        if any(u in desc_low or u in art_title.lower() for u in ['university', 'college of ', 'high school', 'educational institution']):
                            continue
                    if is_hotel_query:
                        if not any(hk in extract_low for hk in ['hotel', 'resort', 'palace hotel', 'ryokan', 'hospitality', 'accommodation', 'luxury hotel', 'historic hotel', 'skyscraper']):
                            continue
                    orig_info = data2.get('originalimage', {}) if isinstance(data2.get('originalimage'), dict) else {}
                    orig_w = int(orig_info.get('width') or 0)
                    if 0 < orig_w < 800:
                        continue
                    img = data2.get('thumbnail', {}).get('source') or orig_info.get('source')
                    if img and _is_valid_image_url(img) and not _has_bad_media_term(img):
                        img = re.sub(r'\?.*$', '', img)
                        # Wikimedia CDN only permits stepped thumbnail widths (960, 1280, 1920)
                        if '/thumb/' in img and orig_w >= 1920:
                            img = re.sub(r'/\d+px-', '/1920px-', img)
                        elif '/thumb/' in img and orig_w >= 1280:
                            img = re.sub(r'/\d+px-', '/1280px-', img)
                        elif '/thumb/' in img and orig_w >= 960:
                            img = re.sub(r'/\d+px-', '/960px-', img)
                        elif orig_info.get('source') and 800 <= orig_w < 2400:
                            img = re.sub(r'\?.*$', '', orig_info['source'])
                        elif '/thumb/' in img and orig_w == 0:
                            img = re.sub(r'/\d+px-', '/960px-', img)
                        if img not in out:
                            out.append(img)
                            if len(out) >= limit:
                                return out
    except Exception:
        pass
    return out


def _fetch_wikidata_p18(search_q, subject_q, limit, is_hotel_query=False):
    """Queries Wikidata entities for a matching landmark/hotel and resolves its P18 Wikimedia Commons photo."""
    out = []
    hdr = {'User-Agent': 'TripTics/1.0 (https://github.com/chowdary-yashwanth18/TripTics; travel@triptics.org)'}
    try:
        wd_url = f"https://www.wikidata.org/w/api.php?action=wbsearchentities&search={urllib.parse.quote(search_q)}&language=en&format=json&limit=4"
        with urllib.request.urlopen(urllib.request.Request(wd_url, headers=hdr), timeout=4) as resp:
            search_data = json.loads(resp.read().decode())
        cand_ids = []
        for item in search_data.get('search', []):
            eid = item.get('id', '')
            label = item.get('label', '')
            desc = (item.get('description') or '').lower()
            if not eid or not label:
                continue
            if any(b in desc for b in ['disambiguation', 'film', 'song', 'album', 'novel', 'species', 'taxon', 'athlete', 'politician', 'actor', 'municipality']):
                continue
            if is_hotel_query and desc and not any(hk in desc for hk in ['hotel', 'resort', 'palace', 'inn', 'hospitality', 'building', 'ryokan', 'castle', 'casino']):
                continue
            if _score_media_match(subject_q, f"{label} {desc}", is_hotel_query=is_hotel_query) >= 3:
                cand_ids.append(eid)
        if not cand_ids:
            return out

        ent_url = f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={urllib.parse.quote('|'.join(cand_ids[:2]))}&props=claims&format=json"
        with urllib.request.urlopen(urllib.request.Request(ent_url, headers=hdr), timeout=4) as resp2:
            ent_data = json.loads(resp2.read().decode())
        filenames = []
        for eid in cand_ids[:2]:
            p18 = ent_data.get('entities', {}).get(eid, {}).get('claims', {}).get('P18', [])
            for claim in p18[:2]:
                val = claim.get('mainsnak', {}).get('datavalue', {}).get('value')
                if isinstance(val, str) and not _has_bad_media_term(val):
                    filenames.append(f"File:{val}")
        if not filenames:
            return out

        ci_url = f"https://commons.wikimedia.org/w/api.php?action=query&titles={urllib.parse.quote('|'.join(filenames[:limit]))}&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=1920&format=json"
        with urllib.request.urlopen(urllib.request.Request(ci_url, headers=hdr), timeout=4) as resp3:
            ci_data = json.loads(resp3.read().decode())
        for pinfo in ci_data.get('query', {}).get('pages', {}).values():
            ii = pinfo.get('imageinfo', [])
            if ii and ii[0].get('mime') in ['image/jpeg', 'image/jpg', 'image/png', 'image/webp']:
                u = re.sub(r'\?utm_source=.*$', '', ii[0].get('thumburl') or ii[0].get('url', ''))
                if _is_valid_image_url(u) and not _has_bad_media_term(u) and u not in out:
                    out.append(u)
                    if len(out) >= limit:
                        return out
    except Exception:
        pass
    return out


def fast_exact_lookup(query, limit=3):
    """0ms lookup against pre-verified official, Wikimedia Commons, and cached verified photos."""
    if not query:
        return []
    raw_q = re.sub(r'\s+', ' ', str(query)).strip()
    low_q = raw_q.lower()
    norm_q = re.sub(r'[,\s]+', ' ', low_q).strip()
    no_paren_q = re.sub(r'\s*\([^)]*\)', '', low_q).strip()
    for k in sorted(EXACT_VERIFIED_PHOTOS.keys(), key=len, reverse=True):
        if k in low_q or k in norm_q:
            ex_urls = list(EXACT_VERIFIED_PHOTOS[k][:limit])
            src_label = 'Verified Wikimedia Commons' if ex_urls and 'wikimedia.org' in ex_urls[0] else 'Verified Official Photo'
            return {'urls': ex_urls, 'is_exact': True, 'source': src_label}
    disk_cache = _load_disk_cache()
    for cand_k in (low_q, norm_q, no_paren_q):
        if cand_k and cand_k in disk_cache:
            entry = disk_cache[cand_k]
            u = entry.get('url') if isinstance(entry, dict) else None
            if u and _is_valid_image_url(u):
                return {'urls': [u][:limit], 'is_exact': True, 'source': entry.get('source', 'Wikipedia / Wikimedia Commons')}
    return None


def fetch_image_meta(query, limit=3, allow_network=True):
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

    # 1. Exact curated property/attraction photo match (0ms, verified photo)
    exact_hit = fast_exact_lookup(raw_q, limit=limit)
    if exact_hit:
        _IMAGE_CACHE[cache_key] = exact_hit
        return {'urls': list(exact_hit['urls']), 'is_exact': True, 'source': exact_hit['source']}

    if not allow_network:
        return {'urls': [], 'is_exact': False, 'source': 'On-Demand Photo Lookup'}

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

    # 3. For hotels, search Wikimedia Commons first by core name; for landmarks, try Wikipedia + Wikidata + Commons across cleaned variants
    clean_full = re.sub(r'[(),]+', ' ', raw_q).strip()
    paren_matches = [p.strip() for p in re.findall(r'\(([^)]{4,})\)', raw_q) if len(p.strip().split()) >= 2 or len(p.strip()) >= 6]
    # Strip trailing city/state tokens when landmark+city fails directly
    words_no_paren = core_q.split()
    shorter_q = ' '.join(words_no_paren[:-1]).strip() if len(words_no_paren) >= 3 else core_q
    shorter_q2 = ' '.join(words_no_paren[:-2]).strip() if len(words_no_paren) >= 4 else shorter_q

    if is_hotel:
        urls = _fetch_commons_ranked(core_q, core_q, limit, is_hotel_query=True)
        if not urls and shorter_q != core_q:
            urls = _fetch_commons_ranked(shorter_q, shorter_q, limit, is_hotel_query=True)
        if not urls and clean_full != core_q:
            urls = _fetch_commons_ranked(clean_full, core_q, limit, is_hotel_query=True)
        if not urls:
            urls = _fetch_wikipedia_exact(core_q, core_q, limit, is_hotel_query=True) or (
                _fetch_wikipedia_exact(shorter_q, shorter_q, limit, is_hotel_query=True) if shorter_q != core_q else []
            )
        if not urls:
            urls = _fetch_wikidata_p18(core_q, core_q, limit, is_hotel_query=True) or (
                _fetch_wikidata_p18(shorter_q, shorter_q, limit, is_hotel_query=True) if shorter_q != core_q else []
            )
    else:
        for q_search, q_subj in [
            (core_q, core_q),
            (shorter_q, shorter_q),
            (shorter_q2, shorter_q2),
            (clean_full, core_q),
        ] + [(pa, pa) for pa in paren_matches]:
            if not q_search or len(q_search) < 3:
                continue
            w_res = _fetch_wikipedia_exact(q_search, q_subj, limit, is_hotel_query=False)
            for u in w_res:
                if u not in urls:
                    urls.append(u)
            if len(urls) >= limit:
                break
            c_res = _fetch_commons_ranked(q_search, q_subj, limit - len(urls), is_hotel_query=False)
            for u in c_res:
                if u not in urls:
                    urls.append(u)
            if len(urls) >= limit:
                break
            wd_res = _fetch_wikidata_p18(q_search, q_subj, limit - len(urls), is_hotel_query=False)
            for u in wd_res:
                if u not in urls:
                    urls.append(u)
            if urls:
                break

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
