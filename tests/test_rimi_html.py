"""The contract of the Rimi HTML-to-JSON layer. When Rimi changes its markup, only rimi_html.py and these tests change."""
import json
import unittest

from grocer.stores import rimi_html
from tests.fakes import fixture_bytes


def text(path):
    return fixture_bytes(path).decode()


def unwrap(path):
    data = json.loads(fixture_bytes(path))
    return data.get("response", data)


class CardsTest(unittest.TestCase):
    def test_card_json(self):
        cards = rimi_html.cards(json.loads(fixture_bytes("rimi/search-kodujuust-xhr.json"))["products"])
        self.assertEqual(cards[0], {
            "id": "992856", "name": "Kohupiim ricotta Piimameister Otto 200g", "category_code": "SH-11-4-21", "brand": None,
            "price": 0.67, "sale_unit": "tk", "regular_price": None, "loyalty_price": None,
            "unit_price": 3.35, "unit_price_unit": "kg", "available": True,
            "url": "https://www.rimi.ee/epood/ee/tooted/piimatooted-munad-juust/kohupiim-kodujuust/kohupiimad/kohupiim-ricotta-piimameister-otto-200g/p/992856",
            "image": "https://rimibaltic-res.cloudinary.com/image/upload/b_white,c_fit,f_jpg,h_960,q_auto,w_960/d_ecommerce:backend-fallback.png/MAT_992856_PCE_EE",
            "step": 1.0, "min": 1.0, "max": 100.0,
        })

    def test_discount_loyalty_unavailable_and_weight(self):
        by_id = {c["id"]: c for c in rimi_html.cards(text("rimi/search-kodujuust.html"))}
        self.assertEqual((by_id["228404"]["price"], by_id["228404"]["regular_price"]), (1.69, 2.19))
        self.assertEqual({k: by_id["815841"][k] for k in ("price", "sale_unit", "loyalty_price")}, {"price": 5.69, "sale_unit": "kg", "loyalty_price": 4.29})
        self.assertFalse(by_id["976836"]["available"])
        self.assertIsNone(by_id["976836"]["price"])


class ProductPageTest(unittest.TestCase):
    def test_full_page(self):
        p = rimi_html.product_page(text("rimi/product-965285.html"))
        self.assertEqual({k: p[k] for k in ("id", "name", "price", "available", "brand", "origin", "manufacturer", "pack_size")},
                         {"id": "965285", "name": "Kodujuust Alma 5% 500g", "price": 2.49, "available": True, "brand": "Alma",
                          "origin": "Eesti", "manufacturer": "Valio Eesti AS", "pack_size": "0.5 kg"})
        self.assertEqual(p["ingredients"], "KODUJUUST, RÕÕSK KOOR, sool")
        self.assertEqual(p["nutrition"], {"per": "100 g/ml", "kcal": 109.0, "fat": 5.0, "saturated_fat": 3.0, "carbs": 3.0,
                                          "sugar": 3.0, "protein": 13.0, "salt": 1.0})
        self.assertTrue(p["images"] and all("MAT_965285" in i for i in p["images"]))
        self.assertEqual(p["unit_price_unit"], "kg")

    def test_produce_has_no_nutrition_but_has_weight_rules(self):
        p = rimi_html.product_page(text("rimi/product-270939.html"))
        self.assertIsNone(p["nutrition"])
        self.assertEqual((p["sale_unit"], p["step"]), ("kg", 0.7))

    def test_allergens_stay_in_the_ingredients(self):
        p = rimi_html.product_page(text("rimi/product-171334.html"))
        self.assertTrue(p["ingredients"] and any(w.isupper() and len(w) > 3 for w in p["ingredients"].split()))


class ProductPageRobustnessTest(unittest.TestCase):
    def test_json_ld_with_raw_control_characters_still_parses(self):
        page = ('<script type="application/ld+json">{"@type": "Product", "sku": "1", "name": "Banaan",'
                ' "description": "rida\tüks\nrida kaks", "offers": {"price": "1.29", "availability": "InStock"}}</script>')
        p = rimi_html.product_page(page.replace("\\t", "\t").replace("\\n", "\n"))
        self.assertEqual((p["name"], p["price"]), ("Banaan", 1.29))

    def test_name_falls_back_to_the_page_title(self):
        p = rimi_html.product_page('<h1 class="name">Banaan Cavendish 1kl, kg</h1><div class="product__main js-product-container" data-product-code="270939"></div>')
        self.assertEqual((p["id"], p["name"]), ("270939", "Banaan Cavendish 1kl, kg"))


class CartTest(unittest.TestCase):
    def test_side_cart_and_summary(self):
        side = unwrap("rimi/cart-09-recalculated-weight.json")["sideCart"]
        extra = unwrap("rimi/cart-categories-and-summary.json")
        cart = rimi_html.cart(side, extra["categories"])
        lines = {l["id"]: l for l in cart["lines"]}
        self.assertEqual(lines["965285"], {"id": "965285", "name": "Kodujuust Alma 5% 500g", "qty": 3.0, "unit": "tk", "total": 7.47,
                                           "gift": False, "substitution_allowed": True})
        self.assertEqual((lines["815841"]["qty"], lines["815841"]["unit"], lines["815841"]["total"]), (1.2, "kg", 6.83))
        self.assertTrue(lines["1312259"]["gift"])
        self.assertEqual((cart["total"], cart["packaging_fee"], cart["missing_to_minimum"]), (16.11, 0.0, 3.89))

    def test_over_minimum(self):
        cart = rimi_html.cart(unwrap("rimi/cart-15-recalculated-over-min.json")["sideCart"])
        self.assertEqual((cart["total"], cart["packaging_fee"], cart["missing_to_minimum"]), (268.46, 3.99, None))


class StoresTest(unittest.TestCase):
    def test_pickup_stores(self):
        stores = rimi_html.pickup_stores(text("rimi/collect-stores-tallinn.html"))
        self.assertEqual(len(stores), 4, "the fixture keeps 4 of the 23 Tallinn stores")
        self.assertTrue(all(set(s) == {"code", "name", "address", "type"} and s["code"] for s in stores))


if __name__ == "__main__":
    unittest.main()


class TimeSlotsTest(unittest.TestCase):
    def test_full_modal_lists_dates_and_todays_slots(self):
        html = text("rimi/timeslots-collect-today.html")
        self.assertEqual(rimi_html.slot_dates(html)[:2], ["2026-11-25", "2026-11-26"])
        slots = rimi_html.time_slots(html, "2026-11-25")
        self.assertEqual(len(slots), 14)
        self.assertEqual(slots[0]["start"], "2026-11-25T08:00")
        self.assertFalse(any(s["available"] for s in slots), "evening: everything taken")
        self.assertEqual(rimi_html.form_token(html), "REDACTED")

    def test_date_fragment(self):
        slots = rimi_html.time_slots(text("rimi/timeslots-collect-2026-11-26.html"), "2026-11-26")
        free = [s for s in slots if s["available"]]
        self.assertEqual(len(free), 13)
        self.assertEqual({k: free[0][k] for k in ("id", "start", "end", "price", "note")},
                         {"id": "8893202704353", "start": "2026-11-26T09:00", "end": "2026-11-26T10:00", "price": 0.0,
                          "note": "Ainult 2 aega veel järel!"})

    def test_home_address_form(self):
        form = rimi_html.address_form(text("rimi/home-user-address-form.html"))
        self.assertEqual(form, {"action": "/epood/ee/checkout/reserve/home/user", "token": "REDACTED",
                                "address_id": "1000000002", "addresses": ["1000000001", "1000000002"]})


class SelectedDateTest(unittest.TestCase):
    def test_selected_date(self):
        self.assertEqual(rimi_html.selected_date(text("rimi/timeslots-collect-today.html")), "2026-11-25")


class ReservationSummaryTest(unittest.TestCase):
    def test_wizard_text(self):
        html = ('<div class="container"><a class="step">Vali tarneviis: Pärnu mnt 10, EE-10148</a>'
                '<div class="step">Tarneaeg: Nov. 28., 08:00 - 09:00</div><span>Broneering on aktiivne 59:52</span></div>')
        self.assertEqual(rimi_html.reservation_summary(html, "2026-11-28"),
                         {"start": "2026-11-28T08:00", "end": "2026-11-28T09:00", "seconds_left": 3592})

    def test_no_reservation(self):
        self.assertEqual(rimi_html.reservation_summary("<div>Vali aeg</div>", "2026-11-28"),
                         {"start": None, "end": None, "seconds_left": None})
