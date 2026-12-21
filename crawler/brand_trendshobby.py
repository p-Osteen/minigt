import json
import logging
import re
from datetime import date
from typing import Dict, List, Optional

from database.db_manager import get_db_session
from database.models import TrendsHobbyProduct

logger = logging.getLogger("crawler")

SITE = "https://p-osteen.github.io/trends-hobby/"
STATUS = {"released": "Released", "preorder": "Pre-Order", "announced": "Announced"}


class TrendsHobbyBrandHandler:
    """
    Mirrors the Trends Hobby Wiki (p-osteen.github.io/trends-hobby), the only source
    for this brand. Its release list is curated by hand, so codes, names and statuses
    are taken as they are, and models removed there are removed here.
    """
    def __init__(self, crawler):
        self.crawler = crawler

    def discover_sources(self) -> List[Dict]:
        return [{"source": "trendshobby_wiki", "url": SITE + "data/releases.json", "meta": {}}]

    def parse_task(self, html_or_json: str, task: Dict) -> Optional[List[Dict]]:
        data = json.loads(html_or_json)
        releases = data.get("releases") or []
        if not releases:
            logger.error("Trends Hobby Wiki returned no releases; keeping the current catalog.")
            return None
        events = {e["id"]: e["name"] for e in data.get("events", [])}

        with get_db_session() as session:
            # Codes were stored as TH-241084K before; compare them without punctuation
            normalize = lambda code: re.sub(r"[^A-Z0-9]", "", re.sub(r"^TH-", "", code.upper()))
            known = {normalize(p.item_number): json.loads(p.attributes or "{}")
                     for p in session.query(TrendsHobbyProduct)}
            session.query(TrendsHobbyProduct).delete()
            for r in releases:
                product = self._to_product(r, events)
                attributes = json.loads(product.attributes)
                previous = known.get(normalize(product.item_number))
                added = previous.get("date_added") if previous is not None else date.today().isoformat()
                if added:
                    attributes["date_added"] = added
                product.attributes = json.dumps(attributes, ensure_ascii=False)
                session.add(product)
        logger.info(f"Trends Hobby Wiki: {len(releases)} releases.")
        return None

    @staticmethod
    def _to_product(r: Dict, events: Dict[str, str]) -> TrendsHobbyProduct:
        year = re.search(r"20\d{2}", r.get("release_date") or "")
        attributes = {"casting": r.get("casting"), "event": events.get(r.get("event")),
                      "limited": r.get("limited"), "description": r.get("description")}
        product = TrendsHobbyProduct(
            toy_brand="Trends Hobby",
            item_number=r.get("sku") or r["id"],
            product_name=r["name"],
            brand=r["make"],
            scale="1:64",
            series="Event Exclusive" if r.get("type") == "Exclusive" else "Regular Line",
            sub_series="Regular",
            source="trendshobby_wiki",
            release_year=int(year.group()) if year else None,
            release_year_confidence="confirmed" if year else None,
            status=STATUS.get(r.get("status"), "Released"),
            attributes=json.dumps({k: v for k, v in attributes.items() if v}, ensure_ascii=False),
        )
        product.set_images([SITE + path for path in r.get("images", [])])
        return product
