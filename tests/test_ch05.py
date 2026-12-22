"""Section 5.1.2: the table of what a format costs is the script's output."""
import csv
import importlib.util
import io
import json
import re
import unittest

from tests import _path  # noqa: F401
from tests._path import BOOK, COMPANION

spec = importlib.util.spec_from_file_location("ch05_formats",
                                              COMPANION / "scripts" / "ch05_formats.py")
formats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(formats)

try:
    import mistral_common  # noqa: F401
    HAVE_TOKENIZER = True
except ImportError:
    HAVE_TOKENIZER = False


class SameInformation(unittest.TestCase):
    def test_every_rendering_carries_all_five_records(self):
        ids = [r[0] for r in formats.RECORDS]
        for name, render in formats.RENDERINGS[:-1]:           # the last swaps ids for UUIDs
            text = render()
            for ticket in ids:
                self.assertIn(ticket, text, name)
            for record in formats.RECORDS:
                self.assertIn(record[4], text, name)           # the subject, word for word
        uuids = formats.RENDERINGS[-1][1]()
        for record in formats.RECORDS:
            self.assertIn(record[1], uuids)

    def test_the_structured_ones_parse_back_to_the_same_rows(self):
        from_csv = list(csv.DictReader(io.StringIO(formats.as_csv())))
        from_json = json.loads(formats.pretty_json())
        self.assertEqual(json.loads(formats.compact_json()), from_json)
        self.assertEqual([r["id"] for r in from_csv], [r["id"] for r in from_json])
        self.assertEqual([float(r["amount"]) for r in from_csv],
                         [r["amount"] for r in from_json])


@unittest.skipUnless(HAVE_TOKENIZER, "needs mistral-common (see scripts/ch05_formats.py)")
class ThePrintedTable(unittest.TestCase):
    def test_the_chapter_prints_what_the_script_counts(self):
        chapter = next((BOOK / "manuscript").glob("ch05_*.md")).read_text(encoding="utf-8")
        printed = {}
        for row in re.findall(r"^\| ([^|]+?) \| ([\d,]+) \| (\d+) \| ([\d.]+)x \|$", chapter, re.M):
            printed[row[0]] = (int(row[1].replace(",", "")), int(row[2]), float(row[3]))
        counted = formats.table()
        self.assertEqual(len(printed), len(counted))
        for (_, chars, tokens, rel), (label, row) in zip(counted, printed.items()):
            self.assertEqual((chars, tokens, round(rel, 1)), row, label)


if __name__ == "__main__":
    unittest.main()
