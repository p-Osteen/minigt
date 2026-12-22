import os
import re
import html
import json
import logging
import urllib.parse
import unicodedata
from typing import List, Dict, Set, Optional
from bs4 import BeautifulSoup

from crawler.diecastsociety import (
    diecastsociety_tasks,
    parse_diecastsociety_post,
    parse_diecastsociety_search,
)
from crawler.retailers import parse_retailer_page, retailer_tasks
from crawler.utils import (
    cell_text,
    expand_table,
    clean_fandom_image_url,
    get_row_product_images
)

logger = logging.getLogger("crawler")


# Common mojibake replacements (UTF-8 bytes misread as Latin-1/Windows-1252)
_MOJIBAKE_MAP = {
    "\u00e3\u0080\u008c": "\u300c",  # Left corner bracket「
    "\u00e3\u0080\u008d": "\u300d",  # Right corner bracket」
    "\u00e2\u0080\u009c": "\u201c",  # Left double quotation "
    "\u00e2\u0080\u009d": "\u201d",  # Right double quotation "
    "\u00e2\u0080\u0093": "\u2013",  # En dash –
    "\u00e2\u0080\u0094": "\u2014",  # Em dash —
    "\u00e2\u0080\u0099": "\u2019",  # Right single quote '
    "\u00e2\u0080\u0098": "\u2018",  # Left single quote '
    "\u00c3\u00a9": "\u00e9",        # é
    "\u00c3\u00ab": "\u00eb",        # ë
    "\u00c3\u00bc": "\u00fc",        # ü
    "\u00c3\u00b6": "\u00f6",        # ö
    "\u00c3\u00a1": "\u00e1",        # á
}

def _fix_mojibake(text: str) -> str:
    """Repair common mojibake encoding issues in product names."""
    if not text:
        return text
    # Try standard re-encode fix
    try:
        fixed = text.encode("latin-1").decode("utf-8")
        if fixed != text:
            return fixed
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    # Fallback: replace known mojibake sequences
    for bad, good in _MOJIBAKE_MAP.items():
        text = text.replace(bad, good)
    # Strip any remaining replacement characters
    text = text.replace("\ufffd", "")
    # Normalize unicode
    text = unicodedata.normalize("NFC", text)
    return text


class Inno64BrandHandler:
    """Crawls INNO64 models from local HTML files, the official shop, the wiki and retailers."""
    STORE_API = "https://www.inno-models.com/wp-json/wc/store/v1/products?per_page=100&page={page}"

    def __init__(self, crawler):
        self.crawler = crawler

    def discover_sources(self) -> List[Dict]:
        pending = []
        
        # 1. Discover from local reference HTML files
        ref_dir = os.path.join(os.path.dirname(__file__), "..", "reference_htmls")
        inno_shop_local = os.path.join(ref_dir, "1. Shop All Collectible Model Cars Online _ Inno Models.html")

        if os.path.exists(inno_shop_local):
            try:
                with open(inno_shop_local, "r", encoding="utf-8") as f:
                    html_content = f.read()
                soup = BeautifulSoup(html_content, "lxml")
                
                # WooCommerce pagination and details discovery
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if "/product/" in href:
                        pending.append({
                            "source": "woocommerce_detail",
                            "url": href,
                            "meta": {"page_url": href}
                        })
                    elif "/shop/" in href or "paged=" in href:
                        pending.append({
                            "source": "woocommerce_list",
                            "url": href,
                            "meta": {}
                        })
            except Exception as e:
                logger.error(f"Failed parsing WooCommerce local shop: {e}")

        # 2. Official shop
        # The /shop/ listing now redirects to the homepage; the public WooCommerce
        # Store API returns the whole catalog instead.
        pending.append({
            "source": "woocommerce_api",
            "url": self.STORE_API.format(page=1),
            "meta": {"page": 1}
        })
        # 3. INNO64 wiki: the only source with real release dates (paginated)
        apcontinue = ""
        while True:
            api_url = (
                "https://inno64.fandom.com/api.php?action=query&list=allpages&apnamespace=0&aplimit=500&format=json"
                + (f"&apcontinue={urllib.parse.quote(apcontinue)}" if apcontinue else "")
            )
            res = self.crawler.fetch_url(api_url, use_cache=False)
            if not res:
                break
            data = json.loads(res)
            for p in data.get("query", {}).get("allpages", []):
                pending.append({
                    "source": "fandom",
                    "url": "https://inno64.fandom.com/api.php?action=parse"
                           f"&page={urllib.parse.quote(p['title'])}&format=json&prop=text",
                    "meta": {"page_name": p["title"]}
                })
            apcontinue = data.get("continue", {}).get("apcontinue", "")
            if not apcontinue:
                break

        # 4. DiecastSociety: chronological announcements with exact IN64-* SKUs and target dates
        pending.extend(diecastsociety_tasks("INNO64"))

        return pending + retailer_tasks("INNO64")

    def parse_task(self, html_or_json: str, task: Dict) -> Optional[List[Dict]]:
        source = task["source"]
        meta = task["meta"]
        url = task["url"]

        if source == "retailer":
            return parse_retailer_page(self.crawler, html_or_json, task, "INNO64", self._detect_car_brand)

        elif source == "diecastsociety_search":
            return parse_diecastsociety_search(html_or_json, meta, ("inno64", "inno 64", "inno-models"))

        elif source == "diecastsociety_post":
            parse_diecastsociety_post(self.crawler, html_or_json, url, "INNO64", self._detect_car_brand)

        elif source == "fandom":
            self._parse_fandom_page(html_or_json)

        elif source == "woocommerce_api":
            return self._parse_store_api(html_or_json, meta["page"])

        elif source == "woocommerce_list":
            soup = BeautifulSoup(html_or_json, "lxml")
            new_tasks = []
            
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "/product/" in href:
                    new_tasks.append({
                        "source": "woocommerce_detail",
                        "url": href,
                        "meta": {"page_url": href}
                    })
                elif "/shop/page/" in href or "paged=" in href:
                    new_tasks.append({
                        "source": "woocommerce_list",
                        "url": href,
                        "meta": {}
                    })
            return new_tasks

        elif source == "woocommerce_detail":
            self._parse_woocommerce_detail(html_or_json, url)

        return None

    def _parse_fandom_page(self, payload: str) -> None:
        text = json.loads(payload).get("parse", {}).get("text", {}).get("*", "")
        for table in BeautifulSoup(text, "lxml").find_all("table"):
            rows = expand_table(table)
            if not rows:
                continue
            col = {cell_text(rows[0], i).lower(): i for i in range(len(rows[0]))}
            sku_idx = next((col[k] for k in ("sku", "code", "item", "item #", "model #") if k in col), -1)
            desc_idx = next((col[k] for k in ("description", "name", "model", "livery") if k in col), -1)
            if sku_idx == -1 or desc_idx == -1:
                continue
            for row in rows[1:]:
                sku = cell_text(row, sku_idx)
                name = cell_text(row, desc_idx)
                if not re.match(r"IN(64|18)", sku, re.I) or not name:
                    continue
                for extra in ("notes", "color"):
                    value = cell_text(row, col.get(extra, -1))
                    if value and len(value) <= 60 and value.lower() not in name.lower():
                        name = f"{name} - {value}"
                        break
                photo = row[col["photo"]] if col.get("photo", len(row)) < len(row) else None
                year = re.search(r"20[12]\d", cell_text(row, col.get("date", -1)))
                self.crawler._save_or_merge_product(
                    item_number=sku,
                    product_name=name,
                    brand=self._detect_car_brand(name),
                    scale="1:18" if sku.upper().startswith("IN18") else "1:64",
                    series="Diecast",
                    img_urls=get_row_product_images(photo) if photo else [],
                    source="fandom",
                    release_year=int(year.group()) if year else None,
                    release_year_confidence="confirmed" if year else None,
                    status="Released",
                    toy_brand="INNO64",
                )

    def _parse_store_api(self, payload: str, page: int) -> Optional[List[Dict]]:
        products = json.loads(payload)
        if not products:
            return None

        for p in products:
            name = self._clean_inno_name(html.unescape(p.get("name") or ""))
            img_urls = [i["src"] for i in p.get("images", []) if i.get("src")]
            sku = html.unescape(p.get("sku") or "").strip()
            if not sku:
                sku = self._sku_from_images(img_urls) or re.sub(r"[^A-Z0-9]", "", p["slug"].upper())[:40]
            if not name or not sku:
                continue

            categories = [html.unescape(c["name"]) for c in p.get("categories", [])]
            scales = [
                t["name"] for a in p.get("attributes", []) if a.get("name") == "Scale"
                for t in a.get("terms", [])
            ]
            scale = scales[0].replace("/", ":") if scales else "1:64"
            if re.search(r"1[:/]18", name) or sku.upper().startswith("IN18"):
                scale = "1:18"

            # The upload folder is the only release date hint the shop exposes. Uploads
            # before September 2025 are the bulk import of the back catalog.
            release_year = None
            if img_urls:
                m = re.search(r"/uploads/(20\d{2})/(\d{2})/", img_urls[0])
                if m and (int(m.group(1)), int(m.group(2))) >= (2025, 9):
                    release_year = int(m.group(1))

            attributes = {"vehicle_type": ",".join(categories)} if categories else {}
            description = BeautifulSoup(p.get("description") or "", "lxml").get_text(" ", strip=True)
            if description:
                attributes["description"] = self._clean_inno_name(description)

            self.crawler._save_or_merge_product(
                item_number=sku,
                product_name=name,
                brand=self._detect_car_brand(name),
                scale=scale,
                series=categories[0] if categories else "Regular",
                img_urls=img_urls,
                source="official",
                release_year=release_year,
                release_year_confidence="inferred" if release_year else None,
                status="Released",
                toy_brand="INNO64",
                attributes=attributes
            )

        return [{
            "source": "woocommerce_api",
            "url": self.STORE_API.format(page=page + 1),
            "meta": {"page": page + 1}
        }]

    @staticmethod
    def _sku_from_images(img_urls: List[str]) -> str:
        """Product shots are named after the model code, e.g. IN64-R32-RED-1.jpg."""
        for url in img_urls:
            m = re.search(r"/((?:IN64|IN18)[^/]*?)(?:-\d{1,2})*\.\w+$", url, re.I)
            if m:
                return m.group(1).upper()
        return ""

    def _parse_woocommerce_detail(self, html_or_json: str, url: str) -> None:
        soup = BeautifulSoup(html_or_json, "lxml")
        
        title_tag = soup.find("h1", class_="product_title")
        product_name = title_tag.get_text(strip=True) if title_tag else ""
        if not product_name:
            title_tag = soup.find("title")
            if title_tag:
                product_name = title_tag.get_text(strip=True).split("-")[0].strip()

        if not product_name:
            return

        sku_tag = soup.find(class_="sku")
        sku = sku_tag.get_text(strip=True) if sku_tag else ""
        if not sku:
            sku_match = re.search(r"\b(IN64-[A-Z0-9-]+|IN18-R-[A-Z0-9-]+)\b", product_name, re.I)
            if sku_match:
                sku = sku_match.group(1).upper()
        if not sku:
            # Try broader SKU patterns: IN64-xxx, IN18-R-xxx, COKE-xxx, numeric codes
            sku_patterns = [
                r"\b(IN64-[A-Z0-9-]+)\b",
                r"\b(IN18-?R?-[A-Z0-9-]+)\b",
                r"\b(COKE-?\d+)\b",
                r"\b(IN64R?-[A-Z0-9-]+)\b",
            ]
            for pat in sku_patterns:
                sku_match = re.search(pat, product_name, re.I)
                if sku_match:
                    sku = sku_match.group(1).upper()
                    break
            if not sku:
                for pat in sku_patterns:
                    sku_match = re.search(pat, url, re.I)
                    if sku_match:
                        sku = sku_match.group(1).upper()
                        break

        # Images discovery first so we can use image codes for SKU and year
        img_urls = []
        gallery = soup.find(class_=re.compile(r"(images|gallery|slider)", re.I))
        if gallery:
            for img in gallery.find_all("img"):
                src = img.get("src") or img.get("data-src") or ""
                if src and not src.endswith(".gif") and "logo" not in src.lower():
                    img_urls.append(src.split("?")[0])
        
        if not img_urls:
            for img in soup.find_all("img"):
                src = img.get("src") or img.get("data-src") or ""
                if src and "wp-content/uploads" in src and not src.endswith(".gif") and "logo" not in src.lower():
                    img_urls.append(src.split("?")[0])

        # If SKU is still missing or a long slug (>20 chars), extract from image URL code
        if not sku or len(sku) > 20:
            for img_u in img_urls:
                m_code = re.search(r"/([^/]+)-\d+-\d+x\d+\.(?:png|jpg)", img_u)
                if not m_code:
                    m_code = re.search(r"/([^/]+)\.(?:png|jpg)", img_u)
                if m_code:
                    code_cand = m_code.group(1).upper()
                    if 4 <= len(code_cand) <= 22 and not code_cand.isdigit():
                        sku = code_cand
                        break

        if not sku:
            # Last resort: derive from URL slug
            slug_match = re.search(r"/product/([^/]+)/?", url)
            if slug_match:
                slug = slug_match.group(1).replace("-", " ").strip()
                if len(slug) <= 40:
                    sku = re.sub(r"[^A-Z0-9]", "", slug.upper())
            if not sku:
                return

        # Fix mojibake and clean product name
        product_name = self._clean_inno_name(product_name)

        # Detect automotive brand
        brand = self._detect_car_brand(product_name)
        if brand == "INNO64":
            brand_match = re.search(r"^[A-Z0-9\s.-]+(?=\s-\s|\s//)", product_name, re.I)
            if brand_match:
                brand = brand_match.group(0).strip()

        # Parse category tags
        series = "Regular"
        sub_series = "Regular"
        tags = []
        meta_tags = soup.find(class_="tagged_as")
        if meta_tags:
            for a in meta_tags.find_all("a"):
                tags.append(a.get_text(strip=True))

        scale = "1:64"
        if "1:18" in product_name or "1/18" in product_name or "IN18-R" in sku or "IN18R" in sku:
            scale = "1:18"
        elif "1:43" in product_name or "1/43" in product_name:
            scale = "1:43"

        status = "Released"  # nearly everything here is "out of stock"; that is not a pre-order

        # Extract clean description text
        desc_tag = soup.find(class_=re.compile(r"(product-description|woocommerce-product-details__short-description|description)", re.I))
        description = ""
        if desc_tag:
            description = self._clean_inno_name(desc_tag.get_text(strip=True))

        # Extract release year
        release_year = None
        release_year_confidence = None
        ym = re.search(r"\b(20[12]\d)\b", product_name)
        if ym:
            release_year = int(ym.group(1))
            release_year_confidence = "confirmed"
        if not release_year and description:
            ym = re.search(r"\b(20[12]\d)\b", description)
            if ym:
                release_year = int(ym.group(1))
                release_year_confidence = "confirmed"
        if not release_year:
            for img_u in img_urls:
                ym = re.search(r"/wp-content/uploads/(20[12]\d)/", img_u)
                if ym:
                    release_year = int(ym.group(1))
                    release_year_confidence = "inferred"
                    break

        attributes = {}
        if tags:
            attributes["tags"] = tags
        if description:
            attributes["description"] = description

        self.crawler._save_or_merge_product(
            item_number=sku,
            product_name=product_name,
            brand=brand,
            scale=scale,
            series=series,
            img_urls=img_urls,
            source="official",
            release_year=release_year,
            release_year_confidence=release_year_confidence,
            status=status,
            toy_brand="INNO64",
            sub_series=sub_series,
            attributes=attributes
        )

    @staticmethod
    def _clean_inno_name(name: str) -> str:
        """Fix mojibake and clean up product name."""
        if not name:
            return ""
        name = _fix_mojibake(name)
        # Replace word or 「word」 with "word"
        name = re.sub(r"[\ufffd\u300c]+([^\ufffd\u300d]+)[\ufffd\u300d]+", r'"\1"', name)
        name = name.replace("\ufffd", "").replace("", "")
        name = re.sub(r"\s+", " ", name).strip()
        return name

    @staticmethod
    def _detect_car_brand(text: str) -> str:
        """Detect real automotive manufacturer brand from text."""
        car_brands = [
            "Nissan", "Toyota", "Honda", "Mitsubishi", "Mazda", "Subaru", "Ford",
            "Ferrari", "Porsche", "BMW", "Mercedes-Benz", "Mercedes", "Audi", "Lamborghini",
            "Suzuki", "Peugeot", "Chevrolet", "Dodge", "Jaguar", "Alfa Romeo", "Volvo"
        ]
        for cb in car_brands:
            if re.search(r"\b" + re.escape(cb) + r"\b", text, re.I):
                return "Mercedes-Benz" if cb == "Mercedes" else cb
        tl = text.lower()
        if any(k in tl for k in ["skyline", "silvia", "gt-r", "180sx", "fairlady", "patrol", "gtr"]):
            return "Nissan"
        if any(k in tl for k in ["supra", "celica", "ae86", "corolla", "yaris", "chaser", "mr2", "altezza"]):
            return "Toyota"
        if any(k in tl for k in ["civic", "nsx", "integra", "accord", "s2000", "city turbo"]):
            return "Honda"
        if any(k in tl for k in ["lancer", "evolution", "evo", "pajero"]):
            return "Mitsubishi"
        if any(k in tl for k in ["rx-7", "rx-8", "miata", "rx7", "rx8"]):
            return "Mazda"
        if any(k in tl for k in ["f40", "enzo", "testarossa", "458"]):
            return "Ferrari"
        return "INNO64"
