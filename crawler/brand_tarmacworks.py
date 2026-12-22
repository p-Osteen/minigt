import os
import re
import json
import logging
import urllib.parse
from typing import List, Dict, Set, Optional
from bs4 import BeautifulSoup

from crawler.diecastsociety import (
    diecastsociety_tasks,
    parse_diecastsociety_post,
    parse_diecastsociety_search,
)
from crawler.retailers import parse_retailer_page, retailer_tasks
from crawler.utils import cell_text, clean_fandom_image_url, expand_table, get_row_product_images

logger = logging.getLogger("crawler")

class TarmacWorksBrandHandler:
    """Crawls Tarmac Works models from the official Shopify API and Fandom Wiki."""
    def __init__(self, crawler):
        self.crawler = crawler

    def discover_sources(self) -> List[Dict]:
        pending = []
        # 1. Official Shopify products.json
        api_url = "https://www.tarmacworks.com/products.json?limit=250&page=1"
        pending.append({
            "source": "shopify_json",
            "url": api_url,
            "meta": {"page": 1}
        })

        # 2. Exhaustive Fandom Wiki crawl
        apcontinue = ""
        while True:
            api_url = ("https://tarmacworks.fandom.com/api.php?action=query&list=allpages"
                       f"&apnamespace=0&aplimit=500&format=json")
            if apcontinue:
                api_url += f"&apcontinue={urllib.parse.quote(apcontinue)}"
            
            res_json = self.crawler.fetch_url(api_url, use_cache=False)
            if not res_json:
                break
            try:
                data = json.loads(res_json)
                pages = data.get("query", {}).get("allpages", [])
                for p in pages:
                    page_name = p["title"]
                    if any(x in page_name.lower() for x in [":", "main page"]):
                        continue
                    page_api = (f"https://tarmacworks.fandom.com/api.php?action=parse"
                                f"&page={urllib.parse.quote(page_name)}&format=json&prop=text")
                    pending.append({
                        "source": "fandom",
                        "url": page_api,
                        "meta": {"page_name": page_name}
                    })
                apcontinue = data.get("continue", {}).get("apcontinue", "")
                if not apcontinue:
                    break
            except Exception as e:
                logger.error(f"Error fetching Tarmac Works allpages: {e}")
                break

        # 3. DiecastSociety announcements (only lines carrying explicit Tarmac SKUs are kept)
        pending.extend(diecastsociety_tasks("Tarmac+Works"))

        return pending + retailer_tasks("Tarmac Works")

    def parse_task(self, html_or_json: str, task: Dict) -> Optional[List[Dict]]:
        source = task["source"]
        meta = task["meta"]
        if source == "retailer":
            return parse_retailer_page(self.crawler, html_or_json, task, "Tarmac Works", self._detect_car_brand)
        elif source == "diecastsociety_search":
            return parse_diecastsociety_search(html_or_json, meta, ("tarmac works", "tarmac"))
        elif source == "diecastsociety_post":
            parse_diecastsociety_post(self.crawler, html_or_json, task["url"], "Tarmac Works", self._detect_car_brand)

        elif source == "shopify_json":
            try:
                data = json.loads(html_or_json)
                products = data.get("products", [])
                if not products:
                    return None

                for p in products:
                    title = p.get("title", "").strip()
                    if not self._is_model_car(p):
                        continue
                    # Tarmac SKU code format e.g. T64-001-WH or T64R-002-RE
                    sku = p.get("variants", [{}])[0].get("sku", "") or ""
                    if not sku:
                        sku_match = re.search(r"\b(T64R?-[A-Z0-9-]+)\b", title, re.I)
                        if sku_match:
                            sku = sku_match.group(1).upper()
                    
                    if not sku:
                        continue

                    # Clean SKU
                    sku = re.sub(r"\s*\((?:bundle|set)\)", "", sku, flags=re.I).strip()
                    # The blister pack ("T64G-073-RE-B") holds the same car as the box
                    if "(blister)" in title.lower():
                        sku = re.sub(r"-B$", "", sku)
                        title = re.sub(r"\s*\(blister\)", "", title, flags=re.I)

                    # Clean product name
                    product_name = title
                    product_name = re.sub(r"^\s*1[:/]64\s+", "", product_name, flags=re.I)
                    product_name = re.sub(r"\b1[:/]64\s+", "", product_name)
                    product_name = re.sub(r"\s*-\s*(Tarmac Works|(J Collection |Schuco )?COLLAB64).*$", "", product_name, flags=re.I)
                    product_name = re.sub(r"\s*-\s*Tarmac Cards.*$", "", product_name, flags=re.I)
                    product_name = product_name.strip(" -–") or title

                    # Extract car brand
                    brand = self._detect_car_brand(product_name)
                    if brand == "Tarmac Works":
                        vendor = p.get("vendor", "")
                        if vendor and vendor.lower() not in ("tarmac works", "tarmac"):
                            brand = vendor

                    # Series line detection — match all official Tarmac Works product lines
                    series = "Regular"
                    tags = p.get("tags", [])
                    product_type = p.get("product_type", "")
                    for t in tags:
                        tl = t.lower()
                        if "collab64" in tl:
                            series = "COLLAB64"
                        elif "global64" in tl:
                            series = "GLOBAL64"
                        elif "hobby64+" in tl:
                            series = "HOBBY64+"
                        elif "hobby64" in tl:
                            series = "HOBBY64"
                        elif "road64" in tl:
                            series = "ROAD64"
                        elif "parts64" in tl:
                            series = "PARTS64"
                        elif "truck64" in tl or "trucks64" in tl:
                            series = "TRUCKS64"
                        elif "special" in tl or "limited" in tl:
                            if series == "Regular":
                                series = "Special Edition"

                    if series == "Regular":
                        if sku.startswith("T64G-"):
                            series = "GLOBAL64"
                        elif sku.startswith("T64R-"):
                            series = "ROAD64"
                        elif sku.startswith("T64-"):
                            series = "HOBBY64"

                    img_urls = []
                    for img in p.get("images", []):
                        src = img.get("src")
                        if src:
                            img_urls.append(src.split("?")[0])

                    # Years in the title are race seasons ("Le Mans 1984"), not release
                    # years. Listings get re-published, so created_at is the best signal.
                    year = None
                    ym = re.search(r"^(20[12]\d)", p.get("created_at") or p.get("published_at") or "")
                    if ym:
                        year = int(ym.group(1))

                    attributes = {}
                    if tags:
                        attributes["tags"] = tags
                    if product_type:
                        attributes["product_type"] = product_type

                    self.crawler._save_or_merge_product(
                        item_number=sku,
                        product_name=product_name,
                        brand=brand,
                        scale="1:64",
                        series=series,
                        img_urls=img_urls,
                        source="shopify",
                        release_year=year,
                        release_year_confidence="confirmed" if year else None,
                        status="Released",
                        toy_brand="Tarmac Works",
                        attributes=attributes
                    )

                # Next Shopify page
                next_page = meta.get("page", 1) + 1
                return [{
                    "source": "shopify_json",
                    "url": f"https://www.tarmacworks.com/products.json?limit=250&page={next_page}",
                    "meta": {"page": next_page}
                }]
            except Exception as e:
                logger.error(f"Tarmac Works Shopify products page parse error: {e}")
                return None

        elif source == "fandom":
            try:
                res_data = json.loads(html_or_json)
                if "parse" not in res_data or "text" not in res_data["parse"]:
                    return None
                html_content = res_data["parse"]["text"]["*"]
                soup = BeautifulSoup(html_content, "lxml")
            except Exception as e:
                logger.error(f"Tarmac Works Fandom parse error for {meta.get('page_name','?')}: {e}")
                return None

            page_name = meta.get("page_name", "")
            # Line and year overviews only list castings; each model has its own page
            if page_name.isdigit() or re.fullmatch(r"(HOBBY|GLOBAL|ROAD|COLLAB|PARTS|TRUCKS?)\d+\+?", page_name):
                return None
            page_year = int(page_name) if page_name.isdigit() and 2015 <= int(page_name) <= 2030 else None
            car_brand_from_page = self._detect_car_brand(page_name)

            for table in soup.find_all("table"):
                rows = expand_table(table)
                if not rows:
                    continue

                rows = self._fact_sheet_to_rows(rows) or rows
                headers = [cell_text(rows[0], i).lower() for i in range(len(rows[0]))]
                code_idx = name_idx = desc_idx = brand_idx = series_idx = photo_idx = release_idx = -1

                for idx, h in enumerate(headers):
                    if "model #" in h or h in ("code", "item", "sku"):
                        code_idx = idx
                    elif any(k in h for k in ("name", "model")):
                        name_idx = idx
                    elif any(k in h for k in ("description", "livery", "color", "variation")):
                        desc_idx = idx
                    elif any(k in h for k in ("brand", "marque", "make")):
                        brand_idx = idx
                    elif any(k in h for k in ("series", "line")):
                        series_idx = idx
                    elif any(k in h for k in ("photo", "image", "pic")):
                        photo_idx = idx
                    elif any(k in h for k in ("release", "date", "year")):
                        release_idx = idx

                # A two-column SKU / NAME table lists castings, not models
                if sorted(headers) == ["name", "sku"]:
                    continue
                if code_idx == -1 and name_idx == -1 and desc_idx == -1:
                    continue

                for cells in rows[1:]:
                    # 1. SKU extraction
                    item_number = ""
                    if code_idx != -1:
                        item_number = cell_text(cells, code_idx)
                    if not item_number:
                        for i in range(len(cells)):
                            txt = cell_text(cells, i)
                            m = re.search(r"\b(T64[A-Z0-9-]*|T43[A-Z0-9-]*|T18[A-Z0-9-]*)\b", txt)
                            if m:
                                item_number = m.group(1).upper()
                                break

                    if not re.search(r"\d", item_number):
                        continue

                    # 2. Product Name
                    raw_name = ""
                    if name_idx != -1:
                        raw_name = cell_text(cells, name_idx)
                    if not raw_name:
                        raw_name = cell_text(cells, desc_idx)

                    if not raw_name:
                        raw_name = page_name

                    # Combine page name and description if description doesn't include the car name
                    clean_page = re.sub(r"\s*\([^)]*\)", "", page_name).strip()
                    plain = lambda s: re.sub(r"[^A-Z0-9]", "", s.upper())
                    is_sku_page = plain(clean_page) == plain(item_number)
                    if clean_page and not is_sku_page and clean_page.lower() not in raw_name.lower() and not page_name.isdigit():
                        product_name = f"{page_name} - {raw_name}".strip(" -–")
                    else:
                        product_name = raw_name

                    # 3. Automotive Brand
                    brand = "Tarmac Works"
                    if brand_idx != -1:
                        b_txt = cell_text(cells, brand_idx)
                        if b_txt:
                            brand = b_txt
                    if brand == "Tarmac Works":
                        brand = self._detect_car_brand(product_name)
                    if brand == "Tarmac Works" and car_brand_from_page != "Tarmac Works":
                        brand = car_brand_from_page

                    # 4. Series
                    # Series cells are often written vertically ("H O B B Y 6 4")
                    series = cell_text(cells, series_idx).replace(" ", "") or "Regular"
                    if series in ("Regular", "", "-"):
                        if item_number.startswith("T64G-"):
                            series = "GLOBAL64"
                        elif item_number.startswith("T64R-"):
                            series = "ROAD64"
                        elif item_number.startswith("T64-"):
                            series = "HOBBY64"

                    # 5. Release Year
                    release_year = page_year
                    release_year_confidence = "confirmed" if release_year else None
                    if release_idx != -1:
                        rel_val = cell_text(cells, release_idx)
                        ym = re.search(r"(20\d{2})", rel_val)
                        if ym:
                            y = int(ym.group(1))
                            if 2015 <= y <= 2030:
                                release_year = y
                                release_year_confidence = "confirmed"

                    # 6. Images
                    photo = cells[photo_idx] if 0 <= photo_idx < len(cells) else None
                    img_urls = get_row_product_images(photo) if photo else []
                    if not img_urls and photo:
                        img_tag = photo.find("img")
                        if img_tag:
                            img_url = img_tag.get("data-src") or img_tag.get("src", "")
                            if img_url and "data:image" not in img_url:
                                img_urls = [clean_fandom_image_url(img_url)]
                    if not img_urls and is_sku_page:
                        # Single-model pages keep their photos outside the table
                        for img in soup.find_all("img"):
                            src = img.get("data-src") or img.get("src", "")
                            if src.startswith("http"):
                                img_urls.append(clean_fandom_image_url(src))
                        # Photos are named after the model; the rest are event logos
                        named = [u for u in img_urls if clean_page.split(" ")[0].lower() in urllib.parse.unquote(u).lower()]
                        img_urls = named or img_urls

                    self.crawler._save_or_merge_product(
                        item_number=item_number,
                        product_name=product_name,
                        brand=brand,
                        scale="1:64",
                        series=series,
                        img_urls=img_urls,
                        source="fandom",
                        release_year=release_year,
                        release_year_confidence=release_year_confidence,
                        status="Cancelled" if "(cancelled)" in page_name.lower() else "Released",
                        toy_brand="Tarmac Works"
                    )

        return None

    @staticmethod
    def _fact_sheet_to_rows(rows: List[List]) -> Optional[List[List]]:
        """
        Single-model pages stack their facts vertically (a "Description" banner, the
        text, then Date / SKU / Series rows). Turns that into a header and one data row.
        """
        labels = {cell_text(r, 0).lower(): r[1] for r in rows if len(r) > 1}
        if "sku" not in labels or cell_text(rows[0], 0).lower() != "description" or len(rows) < 2:
            return None
        labels["description"] = rows[1][0]
        header = BeautifulSoup("".join(f"<td>{k}</td>" for k in labels), "lxml").find_all("td")
        return [header, list(labels.values())]

    @staticmethod
    def _is_model_car(p: Dict) -> bool:
        """The official store also sells trading cards, apparel and other makers' models."""
        if (p.get("vendor") or "").lower() in ("minichamps", "american diorama", "redemption"):
            return False
        product_type = (p.get("product_type") or "").lower()
        if re.match(r"1[/:]\d+", product_type):
            return True
        return not product_type and bool(re.match(r"\s*1[/:](18|43|64)\b", p.get("title") or ""))

    @staticmethod
    def _detect_car_brand(text: str) -> str:
        """Detect real automotive manufacturer brand from text."""
        car_brands = [
            "Porsche", "Ferrari", "Mercedes-Benz", "Mercedes-AMG", "Mercedes",
            "Audi", "BMW", "Nissan", "Toyota", "Honda", "Mitsubishi", "Mazda",
            "Subaru", "Ford", "Chevrolet", "McLaren", "Aston Martin", "Lamborghini",
            "Dodge", "Volkswagen", "Lexus", "Pagani", "RWB", "Koenigsegg"
        ]
        for cb in car_brands:
            if re.search(r"\b" + re.escape(cb) + r"\b", text, re.I):
                if cb in ("Mercedes", "Mercedes-AMG"):
                    return "Mercedes-Benz"
                return cb
        return "Tarmac Works"

