import re
from typing import List, Tuple, Optional

CANONICAL_MAKERS = [
    "Alfa Romeo", "Aston Martin", "Land Rover", "Mercedes-Benz", "Western Star",
    "Acura", "Abarth", "Audi", "BMW", "Bentley", "Bugatti", "Cadillac", "Chevrolet",
    "Datsun", "Dodge", "Ducati", "Ferrari", "Ford", "Honda", "Hyundai", "Jaguar",
    "Lamborghini", "Lancia", "Lincoln", "Lotus", "Maserati", "Mazda", "McLaren",
    "Nissan", "Pagani", "Porsche", "RUF", "Shelby", "Subaru", "Toyota", "Volkswagen",
    "Tyrrell", "Sikorsky", "Isuzu", "Citroën", "Red Bull Racing", "AlphaTauri", 
    "Mitsubishi", "Volvo", "Hino", "Opel", "Saab", "Kimera", "Apollo", "Dallara", "Scania",
    "Toleman", "Yangwang", "Gunther Werks",
    "Sauber", "Haas", "Williams", "Alpine", "Singer", "Peugeot", "Suzuki", "Koenigsegg"
]

MAKER_MAPPING = {
    "ferrari": "Ferrari",
    "subaru": "Subaru",
    "dodge": "Dodge",
    "porsche": "Porsche",
    "volkswagen": "Volkswagen",
    "vw": "Volkswagen",
    "mercedes": "Mercedes-Benz",
    "benz": "Mercedes-Benz",
    "amg": "Mercedes-Benz",
    "maybach": "Mercedes-Benz",
    "silverado": "Chevrolet",
    "corvette": "Chevrolet",
    "camaro": "Chevrolet",
    "eunos": "Mazda",
    "miata": "Mazda",
    "skyline": "Nissan",
    "fairlady": "Nissan",
    "silvia": "Nissan",
    "civic": "Honda",
    "nsx": "Honda",
    "integra": "Honda",
    "s2000": "Honda",
    "supra": "Toyota",
    "ae86": "Toyota",
    "trueno": "Toyota",
    "defender": "Land Rover",
    "range rover": "Land Rover",
    "mustang": "Ford",
    "bronco": "Ford",
    "isuzu": "Isuzu",
    "citroen": "Citroën",
    "citroën": "Citroën",
    "red bull": "Red Bull Racing",
    "alphatauri": "AlphaTauri",
    "sauber": "Sauber",
    "kick sauber": "Sauber",
    "haas": "Haas",
    "williams": "Williams",
    "alpine": "Alpine"
}

# Same lower bounds as the per-brand year checks in classify_product
FIRST_RELEASE_YEAR = {
    "Pop Race": 2019,
    "Tarmac Works": 2015,
    "INNO64": 2016,
    "Trends Hobby": 2020,
}

NOT_A_CAR_BRAND = {
    "MINI GT", "Full Collection", "LB Works", "LB Works Exclusives", "OEM", "Regional Exclusive Items",
    "Shared Toolings (TINY 微影)", "Website Unlisted Models", "Limited Models", "Mijo Exclusives",
    "Oracle", "Range Rover",
}

INNO64_RACING_SERIES = [
    ("Macau Guia", r"macau|\bguia\b"),
    ("JGTC", r"\bJGTC\b"),
    ("JTCC", r"\bJTCC\b"),
    ("JTC", r"\bJTC\b"),
    ("Super Taikyu", r"super taikyu"),
    ("N2", r"\bN2\b"),
]

# Used only when a name mentions no maker: tuner names, then chassis codes
NAME_HINTS = [
    ("RWB", r"rauh.?welt|\brwb|\d{3}rwb"),
    ("Accessories", r"garage tools|wheels?\b|\bbbs\b|te37|\boz (sparco|rally)|work meister|rotiform|outlaw 001"
                    r"|display case|figure set|parking lot|paddock|race day|beach girls|car meet"),
    ("Yangwang", r"yang ?wang"),
    ("Nissan", r"\bv?r3[1-5]\b|bcnr33|bnr3[24]|er34|35 ?gt-?rr|\bs1[345]\b|s30z|\b(240|350|370|400)z|r89c|skyline|silvia"
               r"|laurel|stagea|\b35 final|gt-?r\b|pocket bunny (32|34)|super silhouette 15"),
    ("Mazda", r"\brx-?[378]\b|fd3s|fc3s"),
    ("Toyota", r"\bz?l?86\b|gr ?86|\ba[89]0\b|soarer|chaser|hilux|hiace"),
    ("Honda", r"\be[gfk]\d\b|fl5|\bdc[25]\b"),
    ("Mitsubishi", r"fuso|\bevo(lution)?\b"),
    ("Ferrari", r"\b308\b|\bf40\b"),
    ("Lamborghini", r"miura|countach|hurac"),
    ("McLaren", r"\b720s\b|\bp1\b"),
    ("BMW", r"\be30\b|\be36\b"),
    ("Datsun", r"\b(510|620)\b"),
    ("Porsche", r"\b(911|930|935|964|992|993|997)\b|lbwk997"),
]


def car_brand_from_name(name: str) -> Optional[str]:
    maker = get_manufacturers(name, "", "")[0]
    # "RWB" and "Accessories" say more than a maker mentioned in passing
    for hint, pattern in NAME_HINTS:
        if (not maker or hint in ("RWB",)) and re.search(pattern, name, re.IGNORECASE):
            return hint
    return maker


# The sources spell one category in several ways
CATEGORY_NAMES = {
    "MINI GT": {
        "REGULAR": "Regular", "DIECAST MODEL": "Regular",
        "REGULAR EXCLUSIVE PRODUCT": "Exclusive", "EXCLUSIVE": "Exclusive",
        "EXPO": "Expo", "EXPO 1": "Expo", "EXPO 2": "Expo",
        "LIMITED EDITION": "Limited Edition", "LTDEDN": "Limited Edition",
        "CUSTOM MODEL": "Custom", "REGULAR GIFT BOX": "Gift Box", "SUPER GT SERIES": "Super GT",
        "CHARITY EVENT SPECIAL": "Charity Special", "007 MOVIE CAR": "007 Movie Car",
        "DIRECTOR'S GIFT": "Director's Gift",
    },
    "INNO64": {
        "Regular": "Diecast", "Uncategorized": "Diecast",
        "Boxset Edition": "Box Set", "Limited Editions": "Limited Edition",
    },
}


def is_cancelled_product(name: str, series: str, status: Optional[str]) -> bool:
    """Central check for cancelled or discontinued placeholder models."""
    n = (name or "").lower()
    s = (series or "").lower()
    st = (status or "").lower()
    for word in ["cancelled", "discontinued", "not presented", "cancelled model", "cancelled set"]:
        if word in n or word in s or word in st:
            return True
    
    cleaned_name = re.sub(r"\s+", " ", n).strip()
    if cleaned_name in ("rhd", "lhd"):
        return True
    return False

def get_manufacturers(name: str, brand: str, series: str) -> Tuple[Optional[str], List[str]]:
    """Scan name, brand, and series for makers, sorting by order of appearance."""
    found = []
    nb = f"{name} {brand} {series}".lower()
    
    for maker in CANONICAL_MAKERS:
        maker_lower = maker.lower()
        if maker_lower in nb:
            found.append(maker)
            
    for kw, maker in MAKER_MAPPING.items():
        if kw in nb and maker not in found:
            found.append(maker)
            
    unique_found = []
    for f in found:
        if f not in unique_found:
            unique_found.append(f)
            
    # Sort by position in 'brand + name'
    search_str = f"{brand} {name}".lower()
    def get_pos(maker):
        pos = search_str.find(maker.lower())
        if pos != -1:
            return pos
        for kw, m in MAKER_MAPPING.items():
            if m == maker:
                pos = search_str.find(kw)
                if pos != -1:
                    return pos
        return 999999
        
    unique_found.sort(key=get_pos)
    
    if not unique_found:
        if any(x in nb for x in ["container", "figurine", "pit box", "accessory", "accessories", "trailer"]):
            return "Accessories", ["Accessories"]
        if "pop race" in brand.lower() or "poprace" in brand.lower():
            return "Pop Race", ["Pop Race"]
        return None, []
        
    primary = unique_found[0]
    return primary, unique_found





def classify_product(d: dict, toy_brand: str) -> dict:
    """Apply brand-specific taxonomy and categorization to product dictionary."""
    name = (d.get("product_name") or "").lower()
    series = (d.get("series") or "").lower()

    # Models cannot predate their maker: such a year is the race season or car
    # generation from the title ("Macau 2012"), not a release date.
    if d.get("release_year") and d["release_year"] < FIRST_RELEASE_YEAR.get(toy_brand, 0):
        d["release_year"] = d["release_year_confidence"] = d["year"] = None

    # INNO64 uploaded its back catalog to the new shop from May to August 2025, so
    # that upload date says nothing about when those models came out.
    if (toy_brand == "INNO64" and d.get("release_year") == 2025
            and d.get("release_year_confidence") == "inferred"
            and re.search(r"/uploads/2025/0[5-8]/", (d.get("images") or [""])[0])):
        d["release_year"] = d["release_year_confidence"] = d["year"] = None

    if toy_brand == "MINI GT":
        title = d.get("product_name") or ""
        # Worked out anew every time: a number that was once "not presented" can be
        # announced later, and must not stay marked as cancelled
        d["is_cancelled"] = is_cancelled_product(title, "", d.get("status"))
        if d["is_cancelled"]:
            d["status"] = "Cancelled"
        title = re.sub(r"^cancelled (model|set)\s+", "", title, flags=re.IGNORECASE)
        # BBR models have their own codes; MGT064xx only exists in our database
        bbr = re.match(r"(BBR[A-Z]{3}\d+)\s+", title)
        if bbr:
            d["code"] = bbr.group(1)
            title = title[bbr.end():]
        d["product_name"] = title

    d["series"] = CATEGORY_NAMES.get(toy_brand, {}).get(d.get("series"), d.get("series"))

    # Wiki page names that were once stored as the car brand
    if toy_brand == "MINI GT" and d.get("brand") in NOT_A_CAR_BRAND:
        d["brand"] = d.get("manufacturer") or "MINI GT"

    # A few shop titles leaked into this field ("Toyota Hilux Revo One Make Race")
    if len(d.get("brand") or "") > 20 and d.get("manufacturer"):
        d["brand"] = d["manufacturer"]
    if d.get("brand") in ("LBWK", "Liberty Walk"):
        d["brand"] = toy_brand  # a tuner; look for the car itself in the name

    if toy_brand != "Trends Hobby" and d.get("brand") == toy_brand:
        d["brand"] = car_brand_from_name(d["product_name"]) or toy_brand
    if d.get("manufacturer") in (None, toy_brand):
        d["manufacturer"] = None
        if d.get("brand") and d["brand"] != toy_brand:
            d["manufacturer"] = get_manufacturers(d["product_name"], d["brand"], d.get("series") or "")[0]

    if toy_brand == "Tarmac Works":
        for prefix, scale in (("T43", "1:43"), ("T18", "1:18")):
            if d["item_number"].startswith(prefix):
                d["scale"] = scale

    if toy_brand == "Pop Race":
        sub_series = "Regular"
        if "singer" in name or "singer" in series:
            sub_series = "Singer"
        elif "rwb" in name or "rwb" in series:
            sub_series = "RWB"
        elif "bape" in name or "bape" in series:
            sub_series = "BAPE"
        elif "eva" in name or "evangelion" in name:
            sub_series = "Evangelion Racing"
        d["sub_series"] = sub_series
        
        if "chrome" in name or "chrome" in series:
            d["finish"] = "Chrome"
        else:
            d["finish"] = "Standard"

        # Pop Race Collections (the entries of the wiki's Collection menu)
        series_str = (d.get("series") or "").strip()
        series_lower = series_str.lower()
        
        if "regular" in series_lower:
            collection = "Regular Collection"
        elif "enigma" in series_lower:
            collection = "Enigma"
        elif "event" in series_lower:
            collection = "Event Exclusives"
        elif "dark chrome" in series_lower:
            collection = "Dark Chrome Series"
        elif "ts exclusive" in series_lower:
            collection = "TS Exclusives"
        elif "blind box" in series_lower:
            collection = "Blind Box Series"
        elif "xcartoys" in series_lower:
            collection = "Xcartoys China"
        elif "accessories" in series_lower:
            collection = "Accessories"
        else:
            collection = "Regular Collection"
        d["collection"] = d["series"] = collection

        # Make Categories classification (Japanese, Japanese Tuners, European, American)
        brand_val = (d.get("brand") or "").strip().lower()
        manufacturer_val = (d.get("manufacturer") or "").strip().lower()
        make_haystack = f"{brand_val} {manufacturer_val} {name}".lower()
        
        make = "Other"
        japanese_makes = ["hino", "honda", "datsun", "mazda", "mitsubishi", "nissan", "subaru", "suzuki", "toyota"]
        japanese_tuners_makes = ["re amemiya", "eva racing", "evangelion", "pandem", "rwb", "top secret"]
        european_makes = ["aston martin", "audi", "bentley", "lamborghini", "mclaren", "mercedes-benz", "mercedes", "volkswagen", "vw", "volvo",
                          "porsche", "ferrari", "bmw", "pagani", "bugatti", "peugeot"]
        american_makes = ["chevrolet", "darwinpro", "ford", "shelby", "singer", "topcar", "stinger", "gunther werks"]
        
        # The wiki files these tuners of German and Japanese cars under American
        if any(x in make_haystack for x in ["singer", "darwinpro", "topcar", "stinger", "gunther werks"]):
            make = "American"
        elif any(x in make_haystack for x in japanese_tuners_makes):
            make = "Japanese Tuners"
        elif any(x in make_haystack for x in japanese_makes):
            make = "Japanese"
        elif any(x in make_haystack for x in european_makes):
            make = "European"
        elif any(x in make_haystack for x in american_makes):
            make = "American"
        d["make"] = make

        # Partner that produced the model; the column also holds collection names and notes
        made_by = d.pop("made_by", None) or ""
        for partner in ("Xcartoys", "INNO64", "Tarmac Works", "MINI GT", "Unique Model", "BM Creations", "PARA64"):
            if partner.lower() in made_by.lower():
                d["made_by"] = partner
                break

        d["is_cancelled"] = False

        # Enforce Year filter 2019-2026
        year_str = d.get("year")
        if year_str:
            try:
                y = int(year_str)
                if not (2019 <= y <= 2026):
                    d["year"] = None
            except ValueError:
                d["year"] = None
            
    elif toy_brand == "Tarmac Works":
        series_val = (d.get("series") or "").lower()
        name_lower = name.lower()
        
        # Strictly classify into 8 collections
        if "pit garage" in series_val or "diorama" in series_val or "pit garage" in name_lower:
            d["series"] = "Pit Garage Diorama"
        elif "collab64" in series_val or "collab" in series_val:
            d["series"] = "COLLAB64"
        elif "global64" in series_val or "global" in series_val:
            d["series"] = "GLOBAL64"
        elif "hobby64+" in series_val or "hobby64 +" in series_val:
            d["series"] = "HOBBY64+"
        elif "hobby64" in series_val or "hobby" in series_val:
            d["series"] = "HOBBY64"
        elif "parts64" in series_val or "parts" in series_val:
            d["series"] = "PARTS64"
        elif "road64" in series_val or "road" in series_val:
            d["series"] = "ROAD64"
        elif "truck64" in series_val or "trucks64" in series_val or "truck" in series_val:
            d["series"] = "TRUCKS64"
        else:
            d["series"] = "Regular"

        if "chrome" in name:
            d["finish"] = "Chrome"
        else:
            d["finish"] = "Standard"

        # Allow all valid release years
        year_str = d.get("year")
        if year_str:
            try:
                y = int(year_str)
                if not (2015 <= y <= 2030):
                    d["year"] = None
            except ValueError:
                d["year"] = None

    elif toy_brand == "INNO64":
        # Classify sub_series from product name
        if "top secret" in name:
            d["sub_series"] = "Top Secret"
        elif "liberty walk" in name or "lb works" in name or "lbwk" in name:
            d["sub_series"] = "Liberty Walk"
        elif "rocket bunny" in name or "pandem" in name:
            d["sub_series"] = "Rocket Bunny / Pandem"
        elif "rwb" in name or "rauh-welt" in name:
            d["sub_series"] = "RWB"
        elif "macau" in name or "guia" in name:
            d["sub_series"] = "Macau Guia"
        elif "mad mike" in name:
            d["sub_series"] = "Mad Mike"
        elif "j's racing" in name:
            d["sub_series"] = "J's Racing"
        elif "spoon" in name:
            d["sub_series"] = "Spoon"
        elif "darwinpro" in name:
            d["sub_series"] = "DarwinPRO"
        else:
            d["sub_series"] = d.get("sub_series") or "Regular"

        # Racing series, as in the wiki's menu
        for series_name, pattern in INNO64_RACING_SERIES:
            if re.search(pattern, f"{name} {d.get('description') or ''}", re.IGNORECASE):
                d["racing_series"] = series_name
                break

        # Classify type from parsed metadata
        item_num = (d.get("item_number") or "").upper()
        if "diorama" in name or "kiosk" in name or "dio64" in item_num:
            d["model_type"] = "Diorama"
        elif "resin" in name or "resin" in series or "in18r" in item_num:
            d["model_type"] = "Resin"
        elif "box set" in name or re.search(r"box ?set", series) or "set" in name:
            d["model_type"] = "Box Set"
        else:
            d["model_type"] = "Diecast"

        # Year validation
        year_str = d.get("year")
        if year_str:
            try:
                y = int(year_str)
                if not (2016 <= y <= 2030):
                    d["year"] = None
            except ValueError:
                d["year"] = None
            
    elif toy_brand == "Trends Hobby":
        year_str = d.get("year")
        if year_str:
            try:
                y = int(year_str)
                if not (2020 <= y <= 2030):
                    d["year"] = None
            except ValueError:
                d["year"] = None

    return d


