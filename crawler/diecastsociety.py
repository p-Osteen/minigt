"""
Shared DiecastSociety.com news/announcement scraper.

DiecastSociety publishes regular 1:64 release announcements with manufacturer
model codes (especially for INNO64 and Pop Race, and occasionally MINI GT /
Tarmac Works) plus target delivery months/years. It ranks below official sites
and wikis, and above generic retailers.
"""
import os
import re
from typing import Callable, Dict, List, Optional

from bs4 import BeautifulSoup

from crawler.utils import clean_diecastsociety_image_url, tidy_capitals

CODE_PATTERNS = {
    "INNO64": re.compile(r"\b(IN(?:64|18)R?-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b", re.I),
    "Pop Race": re.compile(r"\b(PR64-?\d{3,4}|PRDC-?\d{2,3}|PRE-?\d{2,3}|PRCC-?\d{2,3}|PRT-?\d{2,3}|BM64[A-Z0-9-]{2,})\b", re.I),
    "Tarmac Works": re.compile(r"\b((?:T64[A-Z]{0,2}|T43|JC64)-[A-Z]*\d{3}-[A-Z0-9]+)(?:-B)?(?![\w-])", re.I),
    "MINI GT": re.compile(r"\b(MGTS\d{4}|MGT\d{5}|KHMG\d{3}|KHC\d{4})(?!\d)", re.I),
}

DEFAULT_SERIES = {
    "INNO64": "Regular",
    "Pop Race": "Regular Collection",
    "Tarmac Works": "HOBBY64",
    "MINI GT": "Regular",
}

MAX_SEARCH_PAGES = 15


def normalize_ds_code(toy_brand: str, code: str) -> str:
    code = code.upper().strip()
    if toy_brand == "Pop Race":
        compact = re.sub(r"[^A-Z0-9]", "", code)
        if re.match(r"^PR64\d{1,3}$", compact):
            return "PR64" + compact[4:].zfill(4)
        if re.match(r"^(PRDC|PRE|PRCC|PRT)\d+$", compact):
            return compact
        return code
    return code


def diecastsociety_tasks(query: str, max_pages: int = MAX_SEARCH_PAGES) -> List[Dict]:
    return [{
        "source": "diecastsociety_search",
        "url": f"https://diecastsociety.com/page/1/?s={query}",
        "meta": {"page": 1, "query": query, "max_pages": max_pages},
    }]


def parse_diecastsociety_search(
    html: str,
    meta: Dict,
    title_keywords: tuple,
) -> List[Dict]:
    soup = BeautifulSoup(html, "lxml")
    new_tasks: List[Dict] = []
    found_articles = False

    for article in soup.find_all("article"):
        title_node = article.find("h2")
        if not title_node:
            continue
        found_articles = True
        link_node = title_node.find("a", href=True)
        if not link_node:
            continue
        url = link_node["href"]
        title_text = link_node.get_text(strip=True)
        tl = title_text.lower()
        if any(kw in tl for kw in title_keywords):
            new_tasks.append({
                "source": "diecastsociety_post",
                "url": url,
                "meta": {"title": title_text},
            })

    page = meta.get("page", 1)
    max_pages = meta.get("max_pages", MAX_SEARCH_PAGES)
    if found_articles and page < max_pages:
        next_page = page + 1
        query = meta.get("query", "")
        new_tasks.append({
            "source": "diecastsociety_search",
            "url": f"https://diecastsociety.com/page/{next_page}/?s={query}",
            "meta": {"page": next_page, "query": query, "max_pages": max_pages},
        })
    return new_tasks


def _infer_target_year(full_text: str) -> Optional[int]:
    """Extracts a target delivery/release year mentioned in the article intro."""
    patterns = [
        r"(?:targeted|slated|scheduled|expected|coming|deliver(?:y|ies)|releases?|arriving)\s+(?:for|in)?\s*(?:Q[1-4]\s+|[A-Za-z]+\s+)?(20[12]\d)\b",
        r"\bQ[1-4]\s+(20[12]\d)\b",
    ]
    head = full_text[:800]
    for pat in patterns:
        m = re.search(pat, head, re.I)
        if m:
            return int(m.group(1))
    return None


def parse_diecastsociety_post(
    crawler,
    html: str,
    post_url: str,
    toy_brand: str,
    detect_brand: Callable[[str], str],
    default_series: Optional[str] = None,
) -> None:
    soup = BeautifulSoup(html, "lxml")
    entry_content = soup.find(class_=re.compile(r"(post-content|entry-content|post-holder)", re.I)) or soup
    full_text = entry_content.get_text("\n")

    code_pattern = CODE_PATTERNS[toy_brand]
    target_year = _infer_target_year(full_text)

    img_dict: Dict[str, str] = {}
    for img in entry_content.find_all("img"):
        src = img.get("src") or img.get("data-src", "")
        if src and "data:image" not in src:
            src_cleaned = clean_diecastsociety_image_url(src)
            filename = os.path.basename(src_cleaned).lower().split(".")[0]
            filename = re.sub(r"-\d+x\d+$", "", filename)
            if filename:
                img_dict[filename] = src_cleaned

    lines = [line.strip() for line in full_text.split("\n") if line.strip()]
    for line in lines:
        codes = code_pattern.findall(line)
        if len(codes) != 1:
            continue
        raw_code = codes[0]
        # Skip trailing punctuation or lines that just reference a code header
        if "product#" in line.lower() or "see above" in line.lower() or "see images" in line.lower():
            continue

        code = normalize_ds_code(toy_brand, raw_code)
        # Strip code and leading separator dashes (including glued dashes like "IN64-MM-P1-01- Mad Mike")
        name_candidate = re.sub(re.escape(raw_code), "", line, count=1, flags=re.I)
        name_candidate = re.sub(r"^\s*[:\-–—]+\s*", "", name_candidate)
        name_candidate = re.sub(r"\s*[:\-–—]+\s*$", "", name_candidate)
        name_candidate = re.sub(r"\(\s*with\s+chase(?:\s+car)?\s*\)", "", name_candidate, flags=re.I)
        name_candidate = re.sub(r"\s{2,}", " ", name_candidate).strip(" :-–—")
        if len(name_candidate) < 4:
            continue
        if name_candidate.isupper():
            name_candidate = tidy_capitals(name_candidate)

        img_urls: List[str] = []
        code_norm = re.sub(r"[^a-z0-9]", "", code.lower())
        slug = re.sub(r"[^a-z0-9]+", "-", name_candidate.lower()).strip("-")
        for key, src in img_dict.items():
            key_norm = re.sub(r"[^a-z0-9]", "", key)
            if (code_norm and code_norm in key_norm) or (len(slug) >= 10 and slug[:10] in key):
                img_urls.append(src)

        scale = "1:18" if code.startswith("IN18") else "1:43" if code.startswith("T43") else "1:64"
        series = default_series or DEFAULT_SERIES.get(toy_brand, "Regular")
        if toy_brand == "Tarmac Works":
            series = {
                "T64G": "GLOBAL64",
                "T64R": "ROAD64",
                "T64S": "COLLAB64",
                "JC64": "COLLAB64",
                "T64MC": "COLLAB64",
                "T43": "HOBBY43",
            }.get(code.split("-")[0], "HOBBY64")

        brand = "KAIDOHOUSE x MINI GT" if code.startswith(("KHMG", "KHC")) else detect_brand(name_candidate)

        crawler._save_or_merge_product(
            item_number=code,
            product_name=name_candidate,
            brand=brand,
            scale=scale,
            series=series,
            img_urls=img_urls,
            source="diecastsociety",
            release_year=target_year,
            release_year_confidence="inferred" if target_year else None,
            status=None,
            toy_brand=toy_brand,
        )

