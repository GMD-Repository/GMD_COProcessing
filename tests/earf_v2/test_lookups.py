"""db/lookups.py: the writers' name lookups read the loaded rows the way the old SQL lookups read their tables."""
import unittest

from _earf_v2.db.lookups import at_level, text


class LookupsTest(unittest.TestCase):
    def test_text_is_the_stored_form(self):
        row = {"a": None, "b": 0, "c": 12, "d": " 08 "}
        self.assertEqual([text(row, k) for k in "abcde"], ["", "", "12", " 08 ", ""])

    def test_at_level_matches_like_case_insensitively(self):
        rows = [{"geographic_level": "1 - Region"}, {"geographic_level": "2 - PROVINCE"},
                {"geographic_level": "4 - Barangay"}, {}, {"geographic_level": None}]
        self.assertEqual(at_level(rows, "2 - Province"), [rows[1]])
        self.assertEqual(at_level(rows, "1 - Region"), [rows[0]])

    def test_no_rows(self):
        self.assertEqual(at_level(None, "1 - Region"), [])
        self.assertEqual(at_level([], "1 - Region"), [])


if __name__ == "__main__":
    unittest.main()
