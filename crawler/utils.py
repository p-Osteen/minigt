import os
import re
import json
import logging
import urllib.parse
from typing import List, Dict, Set, Optional
from bs4 import BeautifulSoup

logger = logging.getLogger("crawler")

def clean_fandom_image_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
        query = parsed.query
        path = parsed.path
        if "/revision/latest" in path:
            parts = path.split("/revision/latest")
            new_path = parts[0] + "/revision/latest"
        else:
            new_path = path
        new_parsed = parsed._replace(path=new_path, query=query)
        return urllib.parse.urlunparse(new_parsed)
    except Exception:
        return url


def clean_diecastsociety_image_url(url: str) -> str:
    if not url:
        return ""
    # Remove WordPress dimension suffix, e.g. -75x50 or -650x320
    cleaned_url = re.sub(r"-\d+x\d+(\.[a-zA-Z0-9]+)$", r"\1", url)
    return cleaned_url


def expand_table(table) -> List[List]:
    """
    Returns a wiki table as rows of cells with rowspan/colspan resolved.

    A cell spanning several rows appears only once in the HTML, so reading each
    <tr> on its own shifts every later column of the following rows to the left.
    Rows of tables nested inside this one are skipped.
    """
    grid: List[List] = []
    carried: Dict[int, list] = {}  # column -> [cell, rows left]
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all(["td", "th"], recursive=False)
        row: List = []
        while cells or any(col >= len(row) for col in carried):
            col = len(row)
            if col in carried:
                cell, left = carried[col]
                row.append(cell)
                if left == 1:
                    del carried[col]
                else:
                    carried[col][1] = left - 1
                continue
            if not cells:
                row.append(None)
                continue
            cell = cells.pop(0)
            rowspan = int(re.sub(r"\D", "", cell.get("rowspan", "")) or 1)
            colspan = int(re.sub(r"\D", "", cell.get("colspan", "")) or 1)
            for _ in range(max(colspan, 1)):
                if rowspan > 1:
                    carried[len(row)] = [cell, rowspan - 1]
                row.append(cell)
        if row:
            grid.append(row)
    return grid


def cell_text(row: List, idx: int) -> str:
    if idx < 0 or idx >= len(row) or row[idx] is None:
        return ""
    return re.sub(r"\s+", " ", row[idx].get_text(" ", strip=True)).strip()


def get_row_product_images(tr) -> List[str]:
    img_urls = []
    seen = set()
    for img in tr.find_all("img"):
        parent_a = img.find_parent("a")
        is_product = False
        if parent_a:
            cls = parent_a.get("class", [])
            if any("image" in c for c in cls):
                is_product = True
        if img.find_parent("figure"):
            is_product = True
        if "thumbimage" in img.get("class", []):
            is_product = True

        if is_product:
            url = ""
            if parent_a and parent_a.get("href", "").startswith("http"):
                url = parent_a["href"]
            else:
                url = img.get("data-src") or img.get("src", "")
                if url and "data:image" not in url:
                    url = clean_fandom_image_url(url)

            if url and "data:image" not in url and url not in seen:
                img_urls.append(url)
                seen.add(url)
    return img_urls


def get_links_from_filters_json(filepath: str) -> List[str]:
    if not os.path.exists(filepath):
        logger.warning(f"Filters JSON file not found: {filepath}")
        return []
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
        
        links = []
        def walk(node):
            if isinstance(node, dict):
                if "link" in node and node["link"]:
                    links.append(node["link"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for x in node:
                    walk(x)
        
        walk(data.get("filters", {}))
        return list(set(links))
    except Exception as e:
        logger.error(f"Error loading links from {filepath}: {e}")
        return []


def tidy_capitals(name: str) -> str:
    """PANDEM POCKET BUNNY 34 WHITE -> Pandem Pocket Bunny 34 White, leaving codes (GT3, LBWK) alone."""
    keep = {"RWB", "LBWK", "EVO", "DLS", "NSX", "LPI", "AMG", "UNO", "EVA", "HKS", "BMW", "STO", "USA", "SGT"}
    return re.sub(
        r"(?<![A-Z0-9])[A-Z]{3,}(?![A-Z0-9])",
        lambda m: m.group() if m.group() in keep else m.group().capitalize(),
        name,
    )
