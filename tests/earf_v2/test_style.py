"""ui/style.py: px sizes follow the QGIS font size; the stylesheet keeps the keyboard-only focus ring."""
import os
import re
import unittest

from _earf_v2.ui.icons import MIRRORED, SHAPES, svg
from _earf_v2.ui.style import TOKENS, scale_px, window_qss

UI = os.path.join(os.path.dirname(__file__), "..", "..", "gmd_processing_tools", "_earf_v2", "ui")


class StyleTest(unittest.TestCase):
    def test_scale_px_grows_fonts_and_lengths(self):
        self.assertEqual(scale_px("a { font-size: 12px; } b { font-size:11px; padding: 4px; }", 1.25),
                         "a { font-size: 15px; } b { font-size: 14px; padding: 4px; }")
        self.assertEqual(scale_px(32, 1.25), 40)

    def test_scale_px_never_shrinks(self):
        self.assertEqual(scale_px("x { font-size: 12px; }", 0.8), "x { font-size: 12px; }")
        self.assertEqual(scale_px(32, 1.0), 32)

    def test_focus_ring_is_keyboard_only(self):
        for dark in (False, True):
            qss = window_qss(TOKENS[dark], 1.5)
            self.assertNotIn("QPushButton:focus", qss)
            self.assertIn('QPushButton[ring="true"]:focus', qss)
            self.assertIn("font-size: 18px", qss)  # 12px buttons at 1.5x
            self.assertNotIn("{t[", qss)

    def test_every_icon_used_exists(self):
        names = set()
        for f in ("dialog.py", "qa_dialog.py"):
            src = open(os.path.join(UI, f), encoding="utf-8").read()
            names |= set(re.findall(r'"lucide", "([a-z0-9-]+)"', src))
            names |= set(re.findall(r'button\("[^"]*", \d+, "([a-z0-9-]+)"', src))
            names |= set(re.findall(r'_create_kpi_card\("[^"]*", "([a-z0-9-]+)"', src))
            names |= set(re.findall(r'lucide_icon\("([a-z0-9-]+)"', src))
            for tab_names in re.findall(r'for i, name in enumerate\(\(([^)]*)\)\)', src):  # tab icons
                names |= set(re.findall(r'"([a-z0-9-]+)"', tab_names))
        self.assertGreater(len(names), 20)
        self.assertEqual(sorted(n for n in names if n not in SHAPES and n not in MIRRORED), [])

    def test_svg_mirrors_and_thickens_small_icons(self):
        self.assertIn('stroke-width="2.4"', svg("x", "#000", 12))
        self.assertIn('stroke-width="2.0"', svg("x", "#000", 24))
        self.assertIn("scale(-1,1)", svg("chevron-left", "#000", 16))


if __name__ == "__main__":
    unittest.main()
