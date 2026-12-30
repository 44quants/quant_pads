# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The docs name real files, every module, and the real defaults."""
from pathlib import Path
import re
import tomllib
import unittest

from quant_pads import app

ROOT = Path(__file__).parent.parent
PAGES = [*ROOT.glob("*.md"), *(ROOT/"docs").rglob("*.md")]


def anchors(page):
    """GitHub-style heading ids."""
    heads = re.findall(r"^#+ (.+)$", page.read_text(), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


class DocsTest(unittest.TestCase):
    def test_links_resolve(self):
        for page in PAGES:
            for link in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
                if link.startswith("http"):
                    continue
                name, _, anchor = link.partition("#")
                target = page.parent/name if name else page
                with self.subTest(page=page.name, link=link):
                    self.assertTrue(target.exists())
                    if anchor:
                        self.assertIn(anchor, anchors(target))

    def test_every_module_is_on_the_map(self):
        text = (ROOT/"docs/architecture.md").read_text()
        src = ROOT/"src/quant_pads"
        for path in src.rglob("*.py"):
            name = str(path.relative_to(src))
            if name not in ("__init__.py", "__main__.py"):
                self.assertIn(f"`{name}`", text)

    def test_example_config_shows_the_defaults(self):
        example = tomllib.loads((ROOT/"examples/config.toml").read_text())
        self.assertEqual(example, app.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
