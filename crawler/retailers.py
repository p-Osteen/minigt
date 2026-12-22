"""
Retailer catalogs shared by all brands.

Shops list new models before the wikis do. They are the lowest-priority source:
they add models nobody else has yet and fill in missing images, but never
overwrite data from an official site or a wiki. Only listings that carry the
manufacturer's own model code are used, since that is what identifies a model.
"""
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
    ],
    "Pop Race": [
        ("treasuredmodels.com", "pop-race"), ("downskale.com", "pop-race"),
        ("www.mobilegaragehk.com", "pop-race"),
        ("www.jcardiecast.com", "pop-race"),
        ("diecastsilkroad.com", "pop-race"),
        ("houseofcarsvirginia.com", "pop-race"),
        ("lot57suppliesdiecastshop.com", "pop-race"),
    ],
    "Tarmac Works": [
        ("treasuredmodels.com", "tarmac-works"), ("downskale.com", "tarmac-works"),
        ("www.mobilegaragehk.com", "tarmac-works"),
        ("diecastsilkroad.com", "tarmac-works"),
        ("houseofcarsvirginia.com", "tarmac-works"),
        ("lot57suppliesdiecastshop.com", "tarmac-works"),
    ],
    "INNO64": [
        ("treasuredmodels.com", "inno64"), ("downskale.com", "inno64"),
        ("www.jcardiecast.com", "inno64"),
        ("diecastsilkroad.com", "inno64"),
        ("houseofcarsvirginia.com", "inno64"),
        ("lot57suppliesdiecastshop.com", "inno64"),
    ],
}

# The capture group is the model code; packaging suffixes (-BL blister, -007E
# English box, trailing C chase) are left out so variants map to one model.
CODE_PATTERNS = {
    "MINI GT": re.compile(r"\b(MGTS\d{4}|MGT\d{5}|KHMG\d{3}|KHC\d{4})(?!\d)", re.I),
    "Pop Race": re.compile(r"\b(PR64-?\d{3,4}|PRDC-?\d{2,3}|PRE-?\d{2,3}|PRCC-?\d{2,3}|PRT-?\d{2,3})(?!\d)", re.I),
    "Tarmac Works": re.compile(r"\b((?:T64[A-Z]{0,2}|T43|JC64)-[A-Z]*\d{3}-[A-Z0-9]+)(?:-B)?(?![\w-])", re.I),
    "INNO64": re.compile(r"\b(IN(?:64|18)R?-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b", re.I),
}

SKIP_TITLE_RE = re.compile(
    r"\b(?:mystery\s+(?:box|amazement)|tarmac\s+cards?|bag\s+charm|display\s+case|bbs\s+tent|tent\s+v\d|bundle|damaged|balance\s+payment|deposit\s+only)\b",
    re.I,
)

NOISE = [
    r"\[?\bpre-?order\b\]?:?", r"\(?\bpre-?order\b\)?:?", r"\(?\bchance of chase!?\)?", r"\bfactory sealed\b",
    r"\b1[/:]64(?:\s+scale)?\b", r"\bdie-?cast\b",
    r"\bblister pack(?:aging)?\b", r"\benglish packaging\b", r"\b(?:mini\s*gt|kaido house|pop race|tarmac works|inno64)\s+x\s+",
    r"^\W*(?:mini\s*gt|kaido house|pop race|tarmac works|inno64)\b",
]


def retailer_tasks(toy_brand: str) -> List[Dict]:
    return [
        {
            "source": "retailer",
            "url": f"https://{store}/collections/{collection}/products.json?limit=250&page=1",
            "meta": {"page": 1},
        }
        for store, collection in STORES.get(toy_brand, [])
    ]


def extract_code(toy_brand: str, sku: str, title: str) -> str:
    sku = re.sub(r"\s+", "", sku) if re.match(r"IN(64|18)", sku, re.I) else sku  # "IN64-FL5JS MAOU"
    match = CODE_PATTERNS[toy_brand].search(sku) or CODE_PATTERNS[toy_brand].search(title)
    if not match and toy_brand == "INNO64":
        match = re.fullmatch(r"(IN(?:64|18)R?-[A-Z0-9]{4,})", sku, re.I)  # one-part codes, SKU field only
    if not match:
        return ""
    code = match.group(1).upper()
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


def clean_title(title: str, code: str) -> str:
    name = title
    for noise in NOISE:
        name = re.sub(noise, " ", name, flags=re.I)
    # The code as written in the title, including any packaging suffix
    name = re.sub(re.escape(code) + r"[\w-]*", " ", name, flags=re.I)
    name = re.sub(r"\b(?:PR64-?\d+|KHMG\d+\w*|KHC\d+|PRT-?\d+|PRE-?\d+|PRDC-?\d+|PRCC-?\d+)\b", " ", name, flags=re.I)
    name = re.sub(r"#\d{3,4}\b", " ", name)  # retailer shorthand like "#1305"
    return re.sub(r"\s+", " ", name).strip(" -–|:,")


def parse_retailer_page(crawler, payload: str, task: Dict, toy_brand: str, detect_brand) -> Optional[List[Dict]]:
    products = json.loads(payload).get("products", [])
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
        name = clean_title(title, code) if code else ""
        preorder = any(re.search(r"pre-?order", text, re.I) for text in [title, sku, *p.get("tags", [])])
        if len(name) < 4:
            continue
        crawler.note_availability(toy_brand, code, preorder)
        crawler._save_or_merge_product(
            item_number=code,
            product_name=name,
            brand="KAIDOHOUSE x MINI GT" if code.startswith(("KHMG", "KHC")) else detect_brand(name),
            scale="1:18" if code.startswith("IN18") else "1:43" if code.startswith("T43") else "1:64",
            series={"T64G": "GLOBAL64", "T64R": "ROAD64", "T64S": "COLLAB64", "JC64": "COLLAB64", "T64MC": "COLLAB64", "T43": "HOBBY43"}.get(
                code.split("-")[0], "HOBBY64") if toy_brand == "Tarmac Works" else "Regular",
            img_urls=[i["src"].split("?")[0] for i in p.get("images", []) if i.get("src")],
            source="retailer",
            toy_brand=toy_brand,
        )

    if len(products) < 250:
        return None
    page = task["meta"]["page"] + 1
    return [{
        "source": "retailer",
        "url": re.sub(r"page=\d+", f"page={page}", task["url"]),
        "meta": {"page": page},
    }]
