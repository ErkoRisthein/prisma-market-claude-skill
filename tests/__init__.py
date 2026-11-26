import os
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "ee-groceries", "skills", "groceries", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def _no_real_browser(*args, **kwargs):
    raise AssertionError("tests must not open a real browser; inject browser_runner")


def _guard_browser():
    from grocer.stores.base import Store
    Store.browser_runner = staticmethod(_no_real_browser)


_guard_browser()
