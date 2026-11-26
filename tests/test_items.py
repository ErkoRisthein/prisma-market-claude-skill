import unittest

from grocer.items import ItemSpec, parse_items, format_items, ItemSpecError


class ParseItemsTest(unittest.TestCase):
    def test_id_and_quantity(self):
        self.assertEqual(parse_items(["T000009015:2"]), [ItemSpec("T000009015", 2.0, False)])

    def test_substitution_flag(self):
        self.assertEqual(parse_items(["965285:1:r"]), [ItemSpec("965285", 1.0, True)])

    def test_quantity_defaults_to_one(self):
        self.assertEqual(parse_items(["965285"]), [ItemSpec("965285", 1.0, False)])

    def test_decimal_quantity_with_comma_or_dot(self):
        self.assertEqual([i.qty for i in parse_items(["a:0,5", "b:1.25"])], [0.5, 1.25])

    def test_duplicates_are_merged_and_any_r_wins(self):
        items = parse_items(["a:1", "b:2", "a:2:r"])
        self.assertEqual(items, [ItemSpec("a", 3.0, True), ItemSpec("b", 2.0, False)])

    def test_rejects_bad_quantity(self):
        for bad in ["a:x", "a:-1", "a:1:z", ":1", "a:1:r:extra"]:
            with self.subTest(bad=bad), self.assertRaises(ItemSpecError):
                parse_items([bad])

    def test_zero_quantity_is_allowed_for_removal(self):
        self.assertEqual(parse_items(["a:0"]), [ItemSpec("a", 0.0, False)])

    def test_round_trip_format(self):
        self.assertEqual(format_items([ItemSpec("a", 2.0, False), ItemSpec("b", 0.6, True)]), "a:2 b:0.6:r")


if __name__ == "__main__":
    unittest.main()
