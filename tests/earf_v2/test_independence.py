import ast
import importlib
import os
import pkgutil
import sys
import unittest

import _earf_v2


class Independence(unittest.TestCase):
    def test_no_coprocessing(self):
        """_earf_v2 has its own core: importing every module must not load the deprecated _coprocessing engine."""
        for m in pkgutil.walk_packages(_earf_v2.__path__, "_earf_v2."):
            importlib.import_module(m.name)
        self.assertEqual([m for m in sys.modules if m.startswith("_coprocessing")], [])
        root = os.path.dirname(_earf_v2.__file__)
        for dirpath, _, files in os.walk(root):
            for fn in files:
                if fn.endswith(".py"):
                    with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
                        tree = ast.parse(f.read())
                    mods = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module] + \
                           [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
                    self.assertEqual([m for m in mods if m.startswith("_coprocessing")], [], fn)

    def test_openpyxl_kept_off_lxml(self):
        # core/excel_utils runs on import of the package: lxml inside QGIS crashes Windows (access violation)
        self.assertIsNone(sys.modules.get("lxml"))
        self.assertEqual(os.environ.get("OPENPYXL_LXML"), "False")


if __name__ == "__main__":
    unittest.main()
