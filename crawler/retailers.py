"""
Retailer catalogs shared by all brands.

Shops list new models before the wikis do. They are the lowest-priority source:
they add models nobody else has yet and fill in missing images, but never
overwrite data from an official site or a wiki. Only listings that carry the
manufacturer's own model code are used, since that is what identifies a model.
"""
import datetime
import html as html_lib
import json
import re
from typing import Dict, List, Optional

STORES = {
    "MINI GT": [
        ("treasuredmodels.com", "mini-gt"), ("treasuredmodels.com", "kaido-house"),
        ("downskale.com", "mini-gt"), ("downskale.com", "kaido-house"),
        ("kaidohouse.com", "all"),
        ("www.jcardiecast.com", "mini-gt"), ("www.jcardiecast.com", "kaido-house"),
        ("diecastsilkroad.com", "minigt"),
        ("houseofcarsvirginia.com", "mini-gt"), ("houseofcarsvirginia.com", "kaido-house"),
        ("lot57suppliesdiecastshop.com", "mini-gt"),
        # Indian dealers (from scrapper) — strong pre-order coverage
        ("kollectibles.in", "mini-gt-india"),
        ("krazycaterpillar.com", "mini-gt"),
        ("www.toymarche.com", "mini-gt"),
        ("toycra.com", "mini-gt"),
        ("www.notatoy.in", "mini-gt"), ("www.notatoy.in", "kaido-house"), ("www.notatoy.in", "pre-orders"),
        ("www.303diecastshop.in", "pre-orders"), ("www.303diecastshop.in", "new-arrivals-po-current-stock"),
        ("thesupertoys.in", "mini-gt"),
    ],
    "Pop Race": [
        ("treasuredmodels.com", "pop-race"), ("downskale.com", "pop-race"),
        ("www.mobilegaragehk.com", "pop-race"),
        ("www.jcardiecast.com", "pop-race"),
        ("diecastsilkroad.com", "pop-race"),
        ("houseofcarsvirginia.com", "pop-race"),
        ("lot57suppliesdiecastshop.com", "pop-race"),
        ("kollectibles.in", "poprace"),
        ("krazycaterpillar.com", "pop-race"),
        ("www.toymarche.com", "pop-race"),
        ("www.notatoy.in", "pop-race"), ("www.notatoy.in", "pre-orders"),
        ("www.303diecastshop.in", "pre-orders"), ("www.303diecastshop.in", "new-arrivals-po-current-stock"),
        ("thesupertoys.in", "pop-race"),
    ],
    "Tarmac Works": [
        ("treasuredmodels.com", "tarmac-works"), ("downskale.com", "tarmac-works"),
        ("www.mobilegaragehk.com", "tarmac-works"),
        ("diecastsilkroad.com", "tarmac-works"),
        ("houseofcarsvirginia.com", "tarmac-works"),
        ("lot57suppliesdiecastshop.com", "tarmac-works"),
        ("kollectibles.in", "tarmac-works"),
        ("www.303diecastshop.in", "pre-orders"), ("www.303diecastshop.in", "new-arrivals-po-current-stock"),
        ("thesupertoys.in", "tarmac-works"),
    ],
    "INNO64": [
        ("treasuredmodels.com", "inno64"), ("downskale.com", "inno64"),
        ("www.jcardiecast.com", "inno64"),
        ("diecastsilkroad.com", "inno64"),
        ("houseofcarsvirginia.com", "inno64"),
        ("lot57suppliesdiecastshop.com", "inno64"),
        ("krazycaterpillar.com", "inno64"),
        ("www.303diecastshop.in", "inno64"), ("www.303diecastshop.in", "pre-orders"),
    ],
}

# Karz & Dolls (Next.js __NEXT_DATA__) — carries dedicated MINI GT / Pop Race pre-orders with ETAs
KND_URLS = {
    "MINI GT": [
        "https://www.karzanddolls.com/pre-orders/pre-order-mini-gt",
        "https://www.karzanddolls.com/mini-gt/mini-gt",
        "https://www.karzanddolls.com/mini-gt/mini-gt-blister-pack",
        "https://www.karzanddolls.com/mini-gt/kaido-house",
    ],
    "Pop Race": [
        "https://www.karzanddolls.com/pre-orders/pre-orders-pop-race",
        "https://www.karzanddolls.com/pop-race/pop-race",
    ],
    "Tarmac Works": [
        "https://www.karzanddolls.com/tarmac-works/tarmac-works",
    ],
    "INNO64": [
        "https://www.karzanddolls.com/inno64/inno64-model-cars",
    ],
}
KND_IMG_BASE = "https://www.karzanddolls.com/karzOffice/public/assets/productimages/"

# WooCommerce Store API dealers (from scrapper)
# ("category=894" on miniaturetoyshop.com is https://miniaturetoyshop.com/product-category/pre-order/)
WC_STORES = {
    "MINI GT": [("tooneywheels.in", "search=mini%20gt"), ("miniaturetoyshop.com", "category=894")],
    "Pop Race": [("tooneywheels.in", "search=pop%20race"), ("miniaturetoyshop.com", "search=pop%20race"), ("miniaturetoyshop.com", "category=894")],
    "Tarmac Works": [("tooneywheels.in", "search=tarmac"), ("miniaturetoyshop.com", "search=tarmac"), ("miniaturetoyshop.com", "category=894")],
    "INNO64": [("tooneywheels.in", "search=inno64"), ("miniaturetoyshop.com", "search=inno64"), ("miniaturetoyshop.com", "category=894")],
}

# Shops whose listings omit "pre-order" tags even for upcoming releases (only trust
# positive pre-order signals from them, never let them mark a model as arrived/released).
NO_ARRIVAL_SIGNAL_HOSTS = {"diecastsilkroad.com"}

# The capture group is the model code; packaging suffixes (-BL blister, -007E
# English box, trailing C chase) are left out so variants map to one model.
CODE_PATTERNS = {
    "MINI GT": re.compile(r"\b(MGTS\d{4}|MGT\d{5}|KHMG\d{3}|KHC\d{4})(?!\d)", re.I),
    "Pop Race": re.compile(r"\b(PR64-?\d{3,4}|PRDC-?\d{2,3}|PRE-?\d{2,3}|PRCC-?\d{2,3}|PRT-?\d{2,3})(?!\d)", re.I),
    "Tarmac Works": re.compile(r"\b((?:T64[A-Z]{0,2}|T43|JC64)-[A-Z]*\d{3}-[A-Z0-9]+)(?:-B)?(?![\w-])", re.I),
    "INNO64": re.compile(r"\b(IN(?:64|18)R?-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b", re.I),
}

# Indian dealer shorthand patterns (only matched when the brand name is directly adjacent;
# years 19xx/20xx are excluded so "MINI GT 2019 Aape" is never misread as MGT02019)
MINIGT_SHORTHAND_RE = re.compile(
    r"\bMINI\s*GT\s+(?:(?:BL(?:IS|SI)TER|BOX)(?:\s+PACKAGING)?\s+)?#?(?!(?:19|20)\d{2}\b)(\d{3,4})(?!\d)",
    re.I,
)
KAIDO_SHORTHAND_RE = re.compile(r"\bKAIDO\s*HOUSE(?:\s*X\s*MINI\s*GT)?\s*#?(\d{3})(?!\d)", re.I)
# Trailing "#1460 (BOX)" / "#1460 BLISTER - Pre-Order" only when "mini gt" is in the text
MINIGT_HASH_RE = re.compile(r"#(?!(?:19|20)\d{2}\b)(\d{3,4})\s*(?:\(?\s*(?:box|blister)\s*\)?|\-\s*pre-?order|$)", re.I)

SKIP_TITLE_RE = re.compile(
    r"\b(?:mystery\s+(?:box|amazement)|tarmac\s+cards?|bag\s+charm|display\s+case|bbs\s+tent|tent\s+v\d|bundle|damaged|balance\s+payment|deposit\s+only)\b",
    re.I,
)

NOISE = [
    r"\[?\bpre-?order\b\]?:?", r"\(?\bpre-?order\b\)?:?", r"\bETA\s+[A-Za-z0-9 ]{0,18}20[12]\d\b",
    r"\(?\bchance of chase!?\)?", r"\bfactory sealed\b",
    r"\b1[/:]64(?:\s+scale)?\b", r"\bdie-?cast\b",
    r"\(?\bbl(?:is|si)ter\s+pack(?:aging)?\)?", r"\(?\bbl(?:is|si)ter\)?", r"\(?\bbox\s+pack(?:aging)?\)?", r"\(box\)",
    r"\benglish packaging\b", r"\b(?:mini\s*gt|kaido house|pop race|tarmac works|inno64)\s+x\s+",
    r"^\W*(?:mini\s*gt|kaido house|pop race|tarmac works|inno64)\b",
]


def retailer_tasks(toy_brand: str) -> List[Dict]:
    tasks: List[Dict] = [
        {
            "source": "retailer",
            "url": f"https://{store}/collections/{collection}/products.json?limit=250&page=1",
            "meta": {"page": 1, "kind": "shopify", "is_po_collection": "pre-order" in collection},
        }
        for store, collection in STORES.get(toy_brand, [])
    ]
    for url in KND_URLS.get(toy_brand, []):
        tasks.append({
            "source": "retailer",
            "url": url,
            "meta": {"kind": "knd", "is_po_collection": "/pre-orders/" in url},
        })
    for store, param in WC_STORES.get(toy_brand, []):
        tasks.append({
            "source": "retailer",
            "url": f"https://{store}/wp-json/wc/store/v1/products?{param}&per_page=100&page=1",
            "meta": {"page": 1, "kind": "wc", "is_po_collection": param == "category=894"},
        })
    return tasks


def extract_code(toy_brand: str, sku: str, title: str) -> str:
    sku = re.sub(r"\s+", "", sku) if re.match(r"IN(64|18)", sku, re.I) else sku  # "IN64-FL5JS MAOU"
    match = CODE_PATTERNS[toy_brand].search(sku) or CODE_PATTERNS[toy_brand].search(title)
    if not match and toy_brand == "INNO64":
        match = re.fullmatch(r"(IN(?:64|18)R?-[A-Z0-9]{4,})", sku, re.I)  # one-part codes, SKU field only
    if not match and toy_brand == "MINI GT" and not re.search(r"\bqube\s*carz?\b", title, re.I):
        for text in (sku, title):
            km = KAIDO_SHORTHAND_RE.search(text)
            if km:
                return f"KHMG{km.group(1).zfill(3)}"
            mm = MINIGT_SHORTHAND_RE.search(text)
            if mm and int(mm.group(1)) >= 1:
                return f"MGT{mm.group(1).zfill(5)}"
        if re.search(r"\bmini\s*gt\b", title, re.I) and not re.search(r"\bkaido\s*house\b", title, re.I):
            hm = MINIGT_HASH_RE.search(title)
            if hm and int(hm.group(1)) >= 1:
                return f"MGT{hm.group(1).zfill(5)}"
    if not match:
        return ""
    code = match.group(1).upper()
    if toy_brand == "Tarmac Works":
        code = re.sub(r"(\d{2})R0C(\d)", r"\1ROC\2", code)  # digit 0 typo in Race of Champions codes
    if toy_brand == "INNO64":
        # Strip Malaysian shop deposit/balance suffixes (e.g. -50 deposit, -PV balance)
        code = re.sub(r"-(?:PV|50|CASE-?PV)$", "", code, flags=re.I)
    if toy_brand == "Pop Race":
        compact = re.sub(r"[^A-Z0-9]", "", code)
        if compact.startswith("PR64"):
            code = "PR64" + compact[4:].zfill(4)
        else:
            code = compact
    return code


def extract_eta_year(text: str) -> Optional[int]:
    m = re.search(r"\bETA[\s\-:]+(?:[A-Za-z]+[\s\-]*)?(20[12]\d)\b", text or "", re.I)
    if not m:
        m = re.search(r"\(\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s*(20[12]\d)\s*\)", text or "", re.I)
    return int(m.group(1)) if m else None


def clean_title(title: str, code: str) -> str:
    name = title
    for noise in NOISE:
        name = re.sub(noise, " ", name, flags=re.I)
    # The code as written in the title, including any packaging suffix
    name = re.sub(re.escape(code) + r"[\w-]*", " ", name, flags=re.I)
    name = re.sub(r"\b(?:PR64-?\d+|KHMG\d+\w*|KHC\d+|PRT-?\d+|PRE-?\d+|PRDC-?\d+|PRCC-?\d+)\b", " ", name, flags=re.I)
    name = re.sub(r"#\d{3,4}\b", " ", name)  # retailer shorthand like "#1305"
    name = re.sub(r"\s+\(\s*\)", " ", name)
    return re.sub(r"\s+", " ", name).strip(" -–|:,")


def _save_listing(
    crawler,
    toy_brand: str,
    detect_brand,
    code: str,
    name: str,
    img_urls: List[str],
    preorder: bool,
    release_year: Optional[int] = None,
    trust_arrival: bool = True,
) -> None:
    if not code or len(name) < 4:
        return
    if preorder or trust_arrival:
        crawler.note_availability(toy_brand, code, preorder)
    crawler._save_or_merge_product(
        item_number=code,
        product_name=name,
        brand="KAIDOHOUSE x MINI GT" if code.startswith(("KHMG", "KHC")) else detect_brand(name),
        scale="1:18" if code.startswith("IN18") else "1:43" if code.startswith("T43") else "1:64",
        series={"T64G": "GLOBAL64", "T64R": "ROAD64", "T64S": "COLLAB64", "JC64": "COLLAB64", "T64MC": "COLLAB64", "T43": "HOBBY43"}.get(
            code.split("-")[0], "HOBBY64") if toy_brand == "Tarmac Works" else "Regular",
        img_urls=img_urls,
        source="retailer",
        release_year=release_year,
        release_year_confidence="inferred" if release_year else None,
        status="Pre-Order" if preorder else None,
        toy_brand=toy_brand,
    )


def _parse_knd_page(crawler, html: str, task: Dict, toy_brand: str, detect_brand) -> None:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return
    page_props = json.loads(m.group(1)).get("props", {}).get("pageProps", {})
    products = []
    for val in page_props.values():
        if isinstance(val, list) and val and isinstance(val[0], dict) and "pro_name" in val[0]:
            products.extend(val)

    is_po_col = task.get("meta", {}).get("is_po_collection", False)
    for p in products:
        title = re.sub(r"\s+", " ", (p.get("pro_name") or "")).strip()
        sku = (p.get("sku") or "").strip()
        if not title or SKIP_TITLE_RE.search(title) or re.search(r"\bdamaged\b", sku, re.I):
            continue
        if (re.search(r"\bchase\b", title, re.I) or re.search(r"\bchase\b", sku, re.I)) and not re.search(r"chance of chase", title, re.I):
            continue
        code = extract_code(toy_brand, sku, title)
        if not code:
            continue
        name = clean_title(title, code)
        preorder = bool(
            is_po_col
            or p.get("is_preorder")
            or re.search(r"pre-?order", f"{title} {sku}", re.I)
        )
        eta_year = extract_eta_year(f"{title} {sku}")
        imgs = [
            KND_IMG_BASE + im["pro_images"]
            for im in (p.get("prd_images") or [])
            if isinstance(im, dict) and im.get("pro_images")
        ]
        _save_listing(crawler, toy_brand, detect_brand, code, name, imgs, preorder, eta_year, trust_arrival=not is_po_col)


def _parse_wc_retailer_page(crawler, payload: str, task: Dict, toy_brand: str, detect_brand) -> Optional[List[Dict]]:
    products = json.loads(payload)
    if not isinstance(products, list) or not products:
        return None
    is_po_col = task.get("meta", {}).get("is_po_collection", False)
    for p in products:
        title = html_lib.unescape((p.get("name") or "")).strip()
        sku = html_lib.unescape((p.get("sku") or "")).strip()
        if not title or SKIP_TITLE_RE.search(title) or re.search(r"\bdamaged\b", sku, re.I):
            continue
        if (re.search(r"\bchase\b", title, re.I) or re.search(r"\bchase\b", sku, re.I)) and not re.search(r"chance of chase", title, re.I):
            continue
        imgs = [i["src"].split("?")[0] for i in (p.get("images") or []) if i.get("src")]
        # Only accept if a genuine manufacturer code is present (ignores internal codes like TW-121226-04).
        # Miniature Toy Shop often places the code in image filenames (e.g. PR640594.jpg).
        code = extract_code(toy_brand, sku, title)
        if not code and imgs:
            code = extract_code(toy_brand, "", " ".join(img.split("/")[-1] for img in imgs))
        if not code:
            continue
        name = clean_title(title, code)
        preorder = bool(is_po_col or re.search(r"pre-?order", f"{title} {sku}", re.I))
        eta_year = extract_eta_year(f"{title} {sku} {re.sub(r'<[^>]+>', ' ', p.get('description') or '')}")
        _save_listing(crawler, toy_brand, detect_brand, code, name, imgs, preorder, eta_year, trust_arrival=not is_po_col)

    if len(products) < 100:
        return None
    page = task["meta"]["page"] + 1
    return [{
        "source": "retailer",
        "url": re.sub(r"page=\d+", f"page={page}", task["url"]),
        "meta": {"page": page, "kind": "wc", "is_po_collection": is_po_col},
    }]


def parse_retailer_page(crawler, payload: str, task: Dict, toy_brand: str, detect_brand) -> Optional[List[Dict]]:
    kind = task.get("meta", {}).get("kind", "shopify")
    if kind == "knd":
        _parse_knd_page(crawler, payload, task, toy_brand, detect_brand)
        return None
    if kind == "wc":
        return _parse_wc_retailer_page(crawler, payload, task, toy_brand, detect_brand)

    products = json.loads(payload).get("products", [])
    is_po_col = task.get("meta", {}).get("is_po_collection", False)
    host = re.sub(r"^https?://([^/]+).*$", r"\1", task.get("url", "")).lower()
    trust_arrival = host not in NO_ARRIVAL_SIGNAL_HOSTS and not is_po_col
    for p in products:
        title = p.get("title", "").strip()
        sku = (p.get("variants") or [{}])[0].get("sku") or ""
        # Skip non-car merch / mystery boxes / damaged items
        if SKIP_TITLE_RE.search(title) or re.search(r"\bdamaged\b", sku, re.I):
            continue
        # A chase is a rare variant packed under the regular model's code
        if (re.search(r"\bchase\b", title, re.I) or re.search(r"\bchase\b", sku, re.I)) and not re.search(r"chance of chase", title, re.I):
            continue
        code = extract_code(toy_brand, sku, title)
        if not code:
            continue
        name = clean_title(title, code)
        eta_year = extract_eta_year(f"{title} {sku}")
        preorder = bool(
            is_po_col
            or (eta_year and eta_year > datetime.date.today().year)
            or any(re.search(r"pre-?order", text, re.I) for text in [title, sku, *p.get("tags", [])])
        )
        imgs = [i["src"].split("?")[0] for i in p.get("images", []) if i.get("src")]
        _save_listing(crawler, toy_brand, detect_brand, code, name, imgs, preorder, eta_year, trust_arrival=trust_arrival)

    if len(products) < 250:
        return None
    page = task["meta"]["page"] + 1
    return [{
        "source": "retailer",
        "url": re.sub(r"page=\d+", f"page={page}", task["url"]),
        "meta": {"page": page, "kind": "shopify", "is_po_collection": is_po_col},
    }]
