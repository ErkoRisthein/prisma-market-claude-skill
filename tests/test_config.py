import os
import stat
import tempfile
import unittest

from grocer.config import parse_env, Config, StateStore


class ParseEnvTest(unittest.TestCase):
    def test_formats(self):
        text = '''
# comment
FIRST_NAME=Jaan
export LAST_NAME="Tamm"
DELIVERY_ADDRESS='Pärnu mnt 10, Tallinn'
DRIVER_INFO=3. korrus # trailing comment
EMPTY=
'''
        self.assertEqual(parse_env(text), {
            "FIRST_NAME": "Jaan", "LAST_NAME": "Tamm", "DELIVERY_ADDRESS": "Pärnu mnt 10, Tallinn",
            "DRIVER_INFO": "3. korrus", "EMPTY": "",
        })


class ConfigTest(unittest.TestCase):
    def test_environment_beats_file_and_legacy_prisma_keys_are_a_fallback(self):
        cfg = Config(file_values={"FIRST_NAME": "File", "PRISMA_PHONE": "+372 555"}, environ={"FIRST_NAME": "Env"})
        self.assertEqual(cfg.get("FIRST_NAME"), "Env")
        self.assertEqual(cfg.get("PHONE"), "+372 555")
        self.assertIsNone(cfg.get("EMAIL"))

    def test_profile(self):
        cfg = Config(file_values={"FIRST_NAME": "Jaan", "LAST_NAME": "Tamm", "POSTCODE": "10148"}, environ={})
        p = cfg.profile()
        self.assertEqual((p.first_name, p.last_name, p.postcode), ("Jaan", "Tamm", "10148"))

    def test_require_names_missing_keys(self):
        cfg = Config(file_values={}, environ={})
        with self.assertRaises(KeyError) as ctx:
            cfg.require("PERSONAL_CODE")
        self.assertIn("PERSONAL_CODE", str(ctx.exception))


class StateStoreTest(unittest.TestCase):
    def test_round_trip_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            s = StateStore(d, "selver")
            self.assertEqual(s.get("cart"), None)
            s.update(cart="abc", token="t")
            self.assertEqual(StateStore(d, "selver").get("cart"), "abc")
            mode = stat.S_IMODE(os.stat(s.path).st_mode)
            self.assertEqual(mode, 0o600)
            s.delete("token")
            self.assertIsNone(StateStore(d, "selver").get("token"))


if __name__ == "__main__":
    unittest.main()
