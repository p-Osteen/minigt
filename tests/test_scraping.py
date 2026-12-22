"""Offline tests for the scraping rules that decide what ends up in the catalog. Run: python -m pytest"""
import json
import os
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crawler.brand_inno64 import Inno64BrandHandler
from crawler.brand_poprace import PopRaceBrandHandler
from crawler.brand_tarmacworks import TarmacWorksBrandHandler
from crawler.crawler import MINI_GTCrawler, availability_key
from crawler.diecastsociety import normalize_ds_code, parse_diecastsociety_post
from crawler.retailers import clean_title, extract_code, parse_retailer_page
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


def test_diecastsociety_inno64_parsing_and_year():
    crawler = FakeCrawler()
    html = (
        '<div class="entry-content">'
        '<p>INNO64 is back with new models targeted for April 2027.</p>'
        '<p>IN64-R35DP-WBK – DARWIN PRO R35 “LIFETIME” WBK (With Chase Car)</p>'
        '<p>IN64-MM-P1-01- Mad Mike P1 GTR-X “Madmac” Drift Car</p>'
        '<p>Product# See above</p>'
        '</div>'
    )
    parse_diecastsociety_post(crawler, html, "https://diecastsociety.com/test/", "INNO64", lambda _: "Nissan")
    assert len(crawler.saved) == 2
    assert crawler.saved[0]["item_number"] == "IN64-R35DP-WBK"
    assert "Chase" not in crawler.saved[0]["product_name"]
    assert crawler.saved[0]["release_year"] == 2027
    assert crawler.saved[1]["item_number"] == "IN64-MM-P1-01"
    assert crawler.saved[1]["product_name"].startswith("Mad Mike")


def test_poprace_and_retailer_normalization_and_filters():
    assert normalize_ds_code("Pop Race", "PR64-282") == "PR640282"
    assert normalize_ds_code("Pop Race", "PR64282") == "PR640282"
    assert extract_code("Pop Race", "PRT-005", "") == "PRT005"
    assert extract_code("Pop Race", "PRE-036", "") == "PRE036"
    assert extract_code("MINI GT", "KHC0027", "") == "KHC0027"
    assert extract_code("INNO64", "IN64-997PP-PIG-50", "") == "IN64-997PP-PIG"

    crawler = FakeCrawler()
    crawler.note_availability = lambda *a, **kw: None
    payload = json.dumps({"products": [
        {"title": "Mystery Amazement box Kaido,Tarmac,Pop Race", "variants": [{"sku": "PR640111"}], "images": [], "tags": []},
        {"title": "Pop Race Honda Civic PR640112", "variants": [{"sku": "PR640112/Chase"}], "images": [], "tags": []},
        {"title": "Pop Race Porsche 911 PR64-113", "variants": [{"sku": "PRE010-Chase/Damaged"}], "images": [], "tags": []},
        {"title": "Pop Race Mazda RX-7 PR64-282", "variants": [{"sku": "PR64-282"}], "images": [], "tags": []},
    ]})
    parse_retailer_page(crawler, payload, {"meta": {"page": 1}, "url": "https://x/products.json?page=1"}, "Pop Race", lambda _: "Mazda")
    assert [p["item_number"] for p in crawler.saved] == ["PR640282"]


def test_inno64_fandom_accepts_alternate_headers():
    crawler = FakeCrawler()
    Inno64BrandHandler(crawler).parse_task(wiki_page(
        "<table><tr><th>Date</th><th>Code</th><th>Model</th></tr>"
        "<tr><td>2021</td><td>IN64-R34-TEST</td><td>Nissan Skyline GT-R R34</td></tr></table>"
    ), {"source": "fandom", "meta": {"page_name": "Test"}, "url": "https://inno64.fandom.com/"})
    assert len(crawler.saved) == 1
    assert crawler.saved[0]["item_number"] == "IN64-R34-TEST"
    assert crawler.saved[0]["release_year"] == 2021


def test_indian_dealer_shorthand_and_negative_cases():
    assert extract_code("MINI GT", "MINI GT 1340", "MINI GT VOLKSWAGEN ID.BUZZ") == "MGT01340"
    assert extract_code("MINI GT", "PREORDER MINI GT 1464 BLISTER PACKAGING ETA JULY 2027", "Nissan S15") == "MGT01464"
    assert extract_code("MINI GT", "KAIDOHOUSE X MINI GT 287", "Nissan Skyline KPGC10") == "KHMG287"
    assert extract_code("MINI GT", "", "Mini GT Lamborghini Revuelto Verde Citrea Matt #1460 BOX - Pre-Order") == "MGT01460"
    # Race car numbers, years, and QubeCarz titles must never be treated as MGT codes
    assert extract_code("MINI GT", "", "Mini GT Porsche 911 GT3 R #77 AO Racing 2024 IMSA") == ""
    assert extract_code("MINI GT", "", "MINI GT 2019 Aape x Eva Racing GT-R") == ""
    assert extract_code("MINI GT", "", "MINI GT 1984 Nurburgring Race of Champions Set") == ""
    assert extract_code("MINI GT", "", "Mini GT QubeCarz Series 2 #007 Skyline") == ""
    # Tarmac R0C digit-zero typo normalizes to ROC
    assert extract_code("Tarmac Works", "T64G-047-84R0C11", "Mercedes 190E") == "T64G-047-84ROC11"
    # KND "BLISTER PACKAGING 1423" shorthand
    assert extract_code("MINI GT", "PREORDER MINI GT BLISTER PACKAGING 1423 ETA SEP 2027", "Nissan 35GT-RR") == "MGT01423"


def test_mts_image_filename_code_and_diecastsilkroad_no_arrival():
    crawler = FakeCrawler()
    flags = []
    crawler.note_availability = lambda tb, code, po: flags.append((tb, code, po))

    # diecastsilkroad omits "pre-order" tags, so it must NOT emit arrived=False
    dsr_payload = json.dumps({"products": [
        {"title": "Hyundai STARIA Ambulance", "variants": [{"sku": "MGT01467-L"}], "images": [], "tags": []},
    ]})
    parse_retailer_page(
        crawler, dsr_payload,
        {"meta": {"kind": "shopify", "page": 1}, "url": "https://diecastsilkroad.com/collections/minigt/products.json?limit=250&page=1"},
        "MINI GT", lambda _: "Hyundai",
    )
    assert flags == []

    # Miniature Toy Shop pre-order category puts Pop Race SKUs in image filenames
    mts_payload = json.dumps([
        {
            "name": "(Pre-Order) Pop Race LB-ER34 Super Silhouette Red (Oct2027)",
            "sku": "",
            "description": "",
            "images": [{"src": "https://miniaturetoyshop.com/wp-content/uploads/2026/12/PR640594-1.jpg"}],
        }
    ])
    parse_retailer_page(
        crawler, mts_payload,
        {"meta": {"kind": "wc", "page": 1, "is_po_collection": True}, "url": "https://miniaturetoyshop.com/wp-json/wc/store/v1/products?category=894&per_page=100&page=1"},
        "Pop Race", lambda _: "Nissan",
    )
    assert crawler.saved[-1]["item_number"] == "PR640594"
    assert crawler.saved[-1]["status"] == "Pre-Order"
    assert crawler.saved[-1]["release_year"] == 2027
    assert ("Pop Race", "PR640594", True) in flags
    # Internal WooCommerce codes must be ignored unless a real manufacturer code is in title
    assert extract_code("Pop Race", "TW-121226-04", "Pop Race Lamborghini Huracan STO (PR640205)") == "PR640205"
    assert extract_code("Tarmac Works", "TW-210626-5", "Tarmac Works Mercedes-AMG F1 W14") == ""


def test_knd_next_data_and_wc_preorder_parsing():
    crawler = FakeCrawler()
    po_flags = []
    crawler.note_availability = lambda tb, code, po: po_flags.append((tb, code, po))

    knd_html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps({"props": {"pageProps": {"ispreorderdata": [
            {
                "pro_name": "PREORDER NISSAN LB-SUPER SILHOUETTE (S15) SILVIA RED",
                "sku": "PREORDER MINI GT 1464 ETA JULY 2027",
                "is_preorder": 1,
                "prd_images": [{"pro_images": "mgt1464.jpg"}],
            }
        ]}}})
        + "</script>"
    )
    parse_retailer_page(
        crawler, knd_html,
        {"meta": {"kind": "knd", "is_po_collection": True}, "url": "https://www.karzanddolls.com/pre-orders/pre-order-mini-gt"},
        "MINI GT", lambda _: "Nissan",
    )
    assert len(crawler.saved) == 1
    assert crawler.saved[0]["item_number"] == "MGT01464"
    assert crawler.saved[0]["release_year"] == 2027
    assert crawler.saved[0]["status"] == "Pre-Order"
    assert crawler.saved[0]["img_urls"][0].endswith("/mgt1464.jpg")
    assert ("MINI GT", "MGT01464", True) in po_flags

    wc_json = json.dumps([
        {"name": "Pop Race Lamborghini Huracan STO (PR64-205)", "sku": "TW-121226-04", "images": []},
        {"name": "Pop Race Mystery Box", "sku": "PR640999", "images": []},
    ])
    parse_retailer_page(
        crawler, wc_json,
        {"meta": {"kind": "wc", "page": 1}, "url": "https://tooneywheels.in/wp-json/wc/store/v1/products?page=1"},
        "Pop Race", lambda _: "Lamborghini",
    )
    assert crawler.saved[1]["item_number"] == "PR640205"
