"""The skill file must only document commands the CLI really has."""
import os
import re
import unittest

from grocer.cli import build_parser
from tests import SCRIPTS

SKILL = os.path.join(os.path.dirname(SCRIPTS), "SKILL.md")


class SkillDocTest(unittest.TestCase):
    def test_every_documented_command_parses(self):
        text = open(SKILL, encoding="utf-8").read()
        commands = set(re.findall(r"^groceries ([a-z-]+)", text, re.M))
        parser_commands = set(build_parser()._subparsers._group_actions[0].choices)
        self.assertTrue(commands)
        self.assertEqual(commands - parser_commands, set())

    def test_frontmatter(self):
        head = open(SKILL, encoding="utf-8").read().split("---")[1]
        self.assertIn("name: groceries", head)
        self.assertIn("allowed-tools: Bash(*groceries*)", head)


if __name__ == "__main__":
    unittest.main()
