"""Tables that are arithmetic are a program's output.

Chapters 72 and 78 print tables computed from a stated model. The model is a
script, and these tests hold the printed cells to it. The first time this was
done, one column of section 72.2 could not be reproduced from the text at all
and two cells of Chapter 78 were a cent out.
"""
import importlib.util
import re
import unittest

from tests import _path  # noqa: F401
from tests._path import BOOK, COMPANION


def script(name: str):
    spec = importlib.util.spec_from_file_location(name, COMPANION / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def chapter(n: int) -> str:
    return next((BOOK / "manuscript").glob(f"ch{n}_*.md")).read_text(encoding="utf-8")


def dollars(cell: str) -> float:
    return float(re.sub(r"[^\d.]", "", cell))


def rows(text: str, first_cell: str) -> list[list[str]]:
    """The body rows of the table whose header starts with `first_cell`."""
    lines = text.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(f"| {first_cell} |"))
    body = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        body.append([c.strip() for c in line.strip("|").split("|")])
    return body


class Chapter72(unittest.TestCase):
    costs = script("ch72_costs")

    def test_the_growth_table(self):
        printed = rows(chapter(72), "Steps")
        computed = self.costs.growth_table()
        self.assertEqual(len(printed), len(computed))
        for cells, (n, none, warm, shared, separate, count) in zip(printed, computed):
            self.assertEqual(int(cells[0]), n)
            for cell, value in zip(cells[1:5], (none, warm, shared, separate)):
                self.assertAlmostEqual(dollars(cell), value, delta=0.005, msg=f"{n} steps")
            self.assertEqual(int(cells[5]), count)

    def test_the_reasoning_table(self):
        printed = rows(chapter(72), "Steps with reasoning")
        for cells, (n, *values) in zip(printed, self.costs.reasoning_table()):
            self.assertEqual(int(cells[0]), n)
            for cell, value in zip(cells[1:], values):
                self.assertAlmostEqual(dollars(cell), value, delta=0.005)

    def test_the_numbers_quoted_in_the_prose(self):
        text = chapter(72)
        c = self.costs
        saved = {n: (1 - shared / warm, 1 - separate / warm)
                 for n, _, warm, shared, separate, _ in c.growth_table()}
        self.assertIn("it saves 18% of the input bill", text)
        self.assertAlmostEqual(saved[40][0], 0.18, delta=0.005)
        self.assertIn("costs 8% more than not compacting", text)
        self.assertAlmostEqual(saved[40][1], -0.08, delta=0.005)
        self.assertIn("save 45% and 25%; at 160, 68% and 57%", text)
        for n, pair in ((80, (0.45, 0.25)), (160, (0.68, 0.57))):
            for got, want in zip(saved[n], pair):
                self.assertAlmostEqual(got, want, delta=0.006)
        self.assertIn("about $0.25", text)
        self.assertAlmostEqual(c.miss_at(40), 0.25, delta=0.005)
        self.assertEqual(round(2 * (1 - c.R) / c.R), 18)          # "eighteen steps"


class Chapters10And30(unittest.TestCase):
    costs = script("ch72_costs")

    def test_the_thirty_and_hundred_step_tables_of_chapter_10(self):
        text = chapter(10)
        tables = [rows(text[i:], "Version") for i in
                  (m.start() for m in re.finditer(r"^\| Version \|", text, re.M))]
        self.assertEqual(len(tables), 2)
        for table, n in zip(tables, (30, 100)):
            computed = self.costs.chapter_10(n)
            for cells, key in zip(table, ("naive", "cached", "compacted")):
                tokens, cost = computed[key]
                self.assertEqual(int(re.match(r"[\d,]+", cells[1]).group().replace(",", "")), tokens)
                self.assertAlmostEqual(dollars(cells[2]), cost, delta=0.0051, msg=f"{n} {key}")
                naive = computed["naive"][1]
                self.assertAlmostEqual(float(cells[3].rstrip("x")), cost / naive, delta=0.006)

    def test_a_broken_prefix_in_chapter_30(self):
        text = chapter(30)
        table = text[text.index("| | Input cost | Ratio |"):].splitlines()[2:6]
        printed = {}
        for line in table:
            cells = [c.strip().strip("*") for c in line.strip("|").split("|")]
            printed[cells[0]] = cells
        c = self.costs
        want = {"No caching at all": c.uncached(40), "Stable prefix, cache warm": c.cached(40),
                "Prefix broken every 5 steps": c.broken_prefix(5),
                "Prefix broken every step": c.broken_prefix(1)}
        for label, value in want.items():
            cells = printed[label]
            self.assertAlmostEqual(dollars(cells[1]), value, delta=0.005, msg=label)
            self.assertAlmostEqual(float(cells[2].rstrip("x")), value / c.cached(40), delta=0.06)


class Chapter78(unittest.TestCase):
    blend = script("ch78_blend")

    def test_the_blended_comparison(self):
        printed = rows(chapter(78), "Design")
        for cells, (design, b) in zip(printed, self.blend.comparison()):
            self.assertAlmostEqual(dollars(cells[1]) / 100, b["resolved"], delta=0.0051, msg=design)
            self.assertAlmostEqual(dollars(cells[2]), b["cost"], delta=0.005, msg=design)
            self.assertAlmostEqual(dollars(cells[4]) / 100, b["harm"], delta=0.0005, msg=design)

    def test_the_sensitivity_table(self):
        printed = rows(chapter(78), "Human escalation cost")
        for cells, (escalation, *values) in zip(printed, self.blend.sensitivity()):
            self.assertEqual(dollars(cells[0].split()[0]), escalation)
            for cell, value in zip(cells[1:], values):
                self.assertAlmostEqual(dollars(cell), value, delta=0.005, msg=f"${escalation}")


if __name__ == "__main__":
    unittest.main()
