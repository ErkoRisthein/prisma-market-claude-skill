import unittest

from grocer.models import Product, Nutrition, compact


class ModelsTest(unittest.TestCase):
    def test_compact_drops_empty_values_recursively(self):
        p = Product(store="selver", id="T1", name="Piim", price=1.0, nutrition=Nutrition(kcal=50.0))
        d = p.to_dict()
        self.assertEqual(d["nutrition"], {"per": "100g", "kcal": 50.0})
        self.assertNotIn("ean", d)
        self.assertNotIn("allergens", d)

    def test_compact_keeps_false_and_zero(self):
        self.assertEqual(compact({"a": 0, "b": False, "c": None, "d": [], "e": {}}), {"a": 0, "b": False})


if __name__ == "__main__":
    unittest.main()
