"""Verify public shopping with the retailer's structured-data shapes."""
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import product_web

HOST = "https://www.10x10.co.kr"
PRODUCT = HOST + "/shopping/category_prd.asp?itemid="
SEARCH = HOST + "/search/renewal/index.asp?rect=%EB%A7%88%EC%9A%B0%EC%8A%A4"
NAME = "엑토 저소음 손목보호 무선 버티컬 마우스 ONMSC-01"


def script(value):
    return '<script type="application/ld+json">' + json.dumps(value) + '</script>'


def listing(*rows, title="마우스 검색결과"):
    return script({"@type": "ItemList", "name": title, "numberOfItems": len(rows),
                   "itemListElement": [{"@type": "ListItem", "position": i, "name": NAME,
                                        "url": url} for i, url in enumerate(rows, 1)]})


def detail(sku, name=NAME, **changes):
    offer = {"@type": "Offer", "url": PRODUCT + sku, "price": "24900", "priceCurrency": "KRW",
             "availability": "https://schema.org/InStock",
             "hasPriceSpecification": {"price": "38000", "priceType": "https://schema.org/ListPrice"},
             **changes}
    return script({"@type": "Product", "sku": sku, "name": name, "offers": offer})


class ProductWebTest(unittest.TestCase):
    def read_result(self, pages):
        def fetch(url, deadline):
            return pages[url]
        with patch.object(product_web, "_fetch_page", side_effect=fetch):
            return product_web.search_web("마우스")

    def test_valid_query(self):
        self.assertEqual(product_web.validate_product_query("  무향  세제  1.5L (2개)  "), "무향 세제 1.5L (2개)")
        self.assertEqual(product_web.validate_product_query("USB-C 1+1 / 2×3"), "USB-C 1+1 / 2×3")

    def test_model_generation_is_not_a_korean_address(self):
        for name in ("에어팟 프로 2", "고프로 12"):
            with self.subTest(name=name):
                self.assertEqual(product_web.validate_product_query(name), name)

    def test_rejects_nonproduct_and_personal_inputs_before_network(self):
        for value in ([], None, " ", "x", "x"*65, "1234", "***", "세제\n2L", "마우스\t검정",
                      "세제\u200b 2L", "https://site.kr", "site.co.kr/test", "user@example.com",
                      "연락 010 1234 5678", "전화 02-123-4567", "주민 910205-1234567",
                      "회원 12345678901", "서울 강남구 테헤란로 123", "서울시 종로구 종로 1", "테헤란로 123", "받는사람 홍길동", "주소 강남로 123"):
            with self.subTest(value=value), self.assertRaises(ValueError) as error:
                product_web.search_web(value)
            if len(str(value)) > 5:
                self.assertNotIn(str(value), str(error.exception))

    def test_search_follows_only_verified_catalogue_ids_and_current_krw_offers(self):
        real = PRODUCT + "6318756"
        results = self.read_result({
            SEARCH: listing("https://other.example/item/6318756", real + "&track=y",
                            real, real, PRODUCT + "2", PRODUCT + "3", PRODUCT + "4", PRODUCT + "5"),
            real: detail("6318756"),
            PRODUCT + "2": detail("2", priceCurrency="USD"),
            PRODUCT + "3": detail("3", availability="https://schema.org/OutOfStock"),
            PRODUCT + "4": detail("41"), PRODUCT + "5": detail("5", name="다른 상품"),
        })
        self.assertEqual(results["source"], "텐바이텐")
        self.assertEqual(results["status"], "ok")
        self.assertEqual(datetime.fromisoformat(results["searched_at"].replace("Z","+00:00")).utcoffset(),
                         timedelta(0))
        self.assertEqual(len(results["items"]), 1)
        item = results["items"][0]
        self.assertEqual((item["name"], item["price"], item["url"]), (NAME, 24900, real))
        for term in ("표시가", "옵션", "배송비"):
            self.assertIn(term, item["condition"])

    def test_caps_detail_fetches_and_results_at_five(self):
        urls = [PRODUCT + str(i) for i in range(1, 8)]
        pages = {SEARCH: listing(*urls)}
        pages.update({url: detail(str(i)) for i, url in enumerate(urls[:5], 1)})
        self.assertEqual([item["url"] for item in self.read_result(pages)["items"]], urls[:5])

    def test_distinguishes_no_matches_from_broken_or_unrelated_pages(self):
        for html, status in [
            ('<meta name="description" content="마우스 관련 상품 0개를 인기순으로 모았어요.">', "empty"),
            ('<meta name="description" content="다른상품 관련 상품 0개를 인기순으로 모았어요.">', "unavailable"),
            ("<html>Maintenance</html>", "unavailable"),
            (listing(PRODUCT + "1", title="다른상품 검색결과"), "unavailable"),
        ]:
            with self.subTest(status=status):
                result = self.read_result({SEARCH: html})
                self.assertEqual((result["status"], result["items"]), (status, []))

    def test_failed_detail_preserves_another_verified_offer(self):
        a, b = PRODUCT + "31", PRODUCT + "32"
        with patch.object(product_web, "_fetch_page", side_effect=[listing(a, b), OSError(), detail("32")]):
            result = product_web.search_web("마우스")
        self.assertEqual([item["url"] for item in result["items"]], [b])

    def test_outage_and_invalid_prices_do_not_become_zero_or_a_fake_match(self):
        with patch.object(product_web, "_fetch_page", side_effect=TimeoutError()):
            self.assertEqual(product_web.search_web("마우스")["status"], "unavailable")
        for price in (None, True, 0, "2.50", "9000000000000000"):
            with self.subTest(price=price):
                url = PRODUCT + "11"
                self.assertEqual(self.read_result({SEARCH:listing(url), url:detail("11", price=price)})["status"],
                                 "unavailable")
