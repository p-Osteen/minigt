"""Offline tests for the scraping rules that decide what ends up in the catalog. Run: python -m pytest"""
import json
import os
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crawler.brand_poprace import PopRaceBrandHandler
from crawler.brand_tarmacworks import TarmacWorksBrandHandler
from crawler.crawler import MINI_GTCrawler, availability_key
from crawler.retailers import clean_title, extract_code
from crawler.utils import cell_text, expand_table, tidy_capitals
from database.classify import car_brand_from_name, classify_product


class FakeCrawler:
    def __init__(self):
        self.saved = []

    def _save_or_merge_product(self, **fields):
        self.saved.append(fields)


def wiki_page(html):
    return json.dumps({"parse": {"text": {"*": html}}})


def table(html):
    return BeautifulSoup(html, "lxml").find("table")


def test_rowspan_does_not_shift_columns():
    grid = expand_table(table(
        "<table><tr><td>Date</td><td>SKU</td><td>Color</td></tr>"
        "<tr><td rowspan=2>May</td><td>T64-003-BK</td><td>Black</td></tr>"
        "<tr><td>T64-003-RE</td><td>Red</td></tr></table>"
    ))
    assert [cell_text(grid[2], i) for i in range(3)] == ["May", "T64-003-RE", "Red"]


def test_tarmac_casting_page_with_merged_cells():
    crawler = FakeCrawler()
    TarmacWorksBrandHandler(crawler).parse_task(wiki_page(
        "<table><tr><td>Date</td><td>SKU</td><td>Series</td><td>Description</td></tr>"
        "<tr><td rowspan=2>May 2017</td><td>T64-003-BK</td><td rowspan=2>H<br>O<br>B<br>B<br>Y<br>6<br>4</td><td>Black</td></tr>"
        "<tr><td>T64-003-RE</td><td>Milano Red</td></tr></table>"
    ), {"source": "fandom", "meta": {"page_name": "Honda Civic Type R FK2"}})
    red = crawler.saved[1]
    assert red["item_number"] == "T64-003-RE"
    assert red["product_name"] == "Honda Civic Type R FK2 - Milano Red"
    assert (red["series"], red["release_year"]) == ("HOBBY64", 2017)


def test_tarmac_single_model_fact_sheet():
    crawler = FakeCrawler()
    TarmacWorksBrandHandler(crawler).parse_task(wiki_page(
        "<table><tr><td colspan=2>Description</td></tr><tr><td colspan=2>Honda Civic EG6 #15</td></tr>"
        "<tr><td>Date</td><td>July 2019</td></tr><tr><td>SKU</td><td>T64-001-94SEA1</td></tr>"
        "<tr><td>Series</td><td>HOBBY64</td></tr></table>"
    ), {"source": "fandom", "meta": {"page_name": "T64-001-94SEA1"}})
    assert len(crawler.saved) == 1
    assert crawler.saved[0]["product_name"] == "Honda Civic EG6 #15"
    assert crawler.saved[0]["release_year"] == 2019


def test_pop_race_menu_and_year_page_keeps_collection():
    crawler = FakeCrawler()
    handler = PopRaceBrandHandler(crawler)
    handler._load_nav_from_wikitext(
        "*Collection\n**[[Enigma]]\n*By Make\n**Japanese\n***[[Honda]]\n****[[Honda S2000]]\n"
        "*By Year / Manufacturer\n**By Year\n***[[2026]]"
    )
    assert handler._get_meta_for_page("Honda S2000")["series"] == "Japanese"
    page = wiki_page("<table><tr><th>Model #</th><th>Model</th></tr><tr><td>PR640001</td><td>Honda S2000</td></tr></table>")
    handler._parse_fandom_list(page, {"page_name": "Enigma"})
    handler._parse_fandom_list(page, {"page_name": "2026"})
    assert [p["series"] for p in crawler.saved] == ["Enigma", "Regular Collection"]
    assert crawler.saved[1]["release_year"] == 2026


def test_retailer_codes_ignore_packaging_variants():
    assert extract_code("MINI GT", "MGT00934-007E", "") == "MGT00934"
    assert extract_code("MINI GT", "", "Mini GT Ford Mustang Blister Packaging MGT01172-BL 1/64") == "MGT01172"
    assert extract_code("Pop Race", "D-001-014", "POP RACE PR64-619 Mercedes-AMG GT3") == "PR640619"
    assert extract_code("Tarmac Works", "T64G-018-PI-B", "") == "T64G-018-PI"
    assert extract_code("MINI GT", "B-010-009", "MINI GT McLaren F1") == ""


def test_retailer_title_cleanup():
    title = "[Pre-Order] Mini GT Lamborghini Urus Viola Blister Packaging MGT01381-BL 1/64 Diecast"
    assert clean_title(title, "MGT01381") == "Lamborghini Urus Viola"


def test_race_season_is_not_a_release_year():
    product = {"item_number": "T64001AB", "product_name": "Honda Civic Motegi 2010", "release_year": 2010, "year": "2010"}
    assert classify_product(product, "Tarmac Works")["release_year"] is None


def test_capitals_are_tidied_but_codes_kept():
    assert tidy_capitals("LB-SUPER SILHOUETTE RX7 (FD3S), WHITE/BLUE") == "LB-Super Silhouette RX7 (FD3S), White/Blue"


def test_car_brand_from_names_without_a_maker():
    assert car_brand_from_name("Rauh-Welt Begriff 993 - Cinderella") == "RWB"
    assert car_brand_from_name("Top Secret Thailand BCNR33 Gold") == "Nissan"
    assert car_brand_from_name("Mitsubishi Lancer Evolution X - Rally Red") == "Mitsubishi"
    assert car_brand_from_name("Model Car Collection VOL.1 - 6 Cars Set") is None


def test_preorder_and_arrival_evidence_is_collected():
    crawler = MINI_GTCrawler()
    crawler.crawler_state = {}
    crawler.note_availability("MINI GT", "MGT01381-BL", preorder=True)
    crawler.note_availability("MINI GT", "MGT01381", preorder=True)
    crawler.note_availability("MINI GT", "MGT00022L", preorder=False)
    assert crawler.crawler_state["availability"]["MINI GT"] == {"preorder": ["MGT01381"], "arrived": ["MGT00022"]}
    assert availability_key("T64-003-RE") == "T64003RE"


def test_newer_code_series_are_recognised():
    assert extract_code("Pop Race", "PRT007", "") == "PRT007"
    assert extract_code("Tarmac Works", "T64MC-026-FB", "") == "T64MC-026-FB"
    assert extract_code("INNO64", "IN64-FL5JS MAOU", "") == "IN64-FL5JSMAOU"


def test_bbr_code_and_stale_cancelled_flag():
    product = classify_product({
        "item_number": "MGT06427", "product_name": "BBRDIE6427 Alfa Romeo 33 Stradale", "brand": "Alfa Romeo",
        "series": "REGULAR", "status": "Pre-Order", "is_cancelled": True,
    }, "MINI GT")
    assert (product["code"], product["product_name"]) == ("BBRDIE6427", "Alfa Romeo 33 Stradale")
    assert product["is_cancelled"] is False
