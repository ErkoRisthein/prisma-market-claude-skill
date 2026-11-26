import unittest

from grocer.units import snap_qty, parse_number, parse_kcal, parse_pack_size


class SnapQtyTest(unittest.TestCase):
    def test_piece_goods_round_up_to_whole(self):
        self.assertEqual(snap_qty(1.2, step=1, minimum=1), (2.0, True))

    def test_exact_multiple_is_untouched(self):
        self.assertEqual(snap_qty(0.6, step=0.3, minimum=0.3), (0.6, False))

    def test_weight_goods_snap_up_to_step_without_float_noise(self):
        self.assertEqual(snap_qty(0.5, step=0.3, minimum=0.3), (0.6, True))
        self.assertEqual(snap_qty(1.0, step=0.35, minimum=0.35), (1.05, True))

    def test_minimum_is_enforced(self):
        self.assertEqual(snap_qty(0.1, step=0.1, minimum=0.5), (0.5, True))

    def test_zero_means_remove(self):
        self.assertEqual(snap_qty(0, step=0.3, minimum=0.3), (0.0, False))


class ParseNumberTest(unittest.TestCase):
    def test_comma_decimal(self):
        self.assertEqual(parse_number("9,10"), 9.1)

    def test_with_unit_and_spaces(self):
        self.assertEqual(parse_number(" 2.5 g"), 2.5)

    def test_less_than_marker(self):
        self.assertEqual(parse_number("<0,5 g"), 0.5)

    def test_missing(self):
        self.assertIsNone(parse_number(None))
        self.assertIsNone(parse_number("-"))


class ParseKcalTest(unittest.TestCase):
    def test_kj_and_kcal(self):
        self.assertEqual(parse_kcal("393.3kJ/94kcal"), 94.0)

    def test_kcal_first(self):
        self.assertEqual(parse_kcal("94 kcal / 393 kJ"), 94.0)

    def test_kj_only_is_converted(self):
        self.assertEqual(parse_kcal("418,4 kJ"), 100.0)

    def test_plain_number_is_kcal(self):
        self.assertEqual(parse_kcal("55"), 55.0)


class ParsePackSizeTest(unittest.TestCase):
    def test_grams_from_name(self):
        self.assertEqual(parse_pack_size("Kodujuust 5%, ALMA, 200 g"), (0.2, "kg"))

    def test_litres(self):
        self.assertEqual(parse_pack_size("Piim 2,5% 1,5L"), (1.5, "l"))

    def test_millilitres(self):
        self.assertEqual(parse_pack_size("Jogurt 330ml"), (0.33, "l"))

    def test_multipack(self):
        self.assertEqual(parse_pack_size("Vesi 6x0,5l"), (3.0, "l"))

    def test_pieces(self):
        self.assertEqual(parse_pack_size("Munad M 10tk"), (10.0, "tk"))

    def test_unknown(self):
        self.assertEqual(parse_pack_size("Kurk Luunja, kg"), (None, None))


if __name__ == "__main__":
    unittest.main()
