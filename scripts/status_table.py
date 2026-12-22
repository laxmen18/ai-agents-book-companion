#!/usr/bin/env python3
"""Regenerate the status table in REPRODUCING.md from the book's VERIFY
inventory (build/verify_inventory.tsv, written by tools/verify_inventory.py).

    python3 ../tools/verify_inventory.py --tsv ../build/verify_inventory.tsv
    python3 scripts/status_table.py
"""
import collections, csv, pathlib, re

HERE = pathlib.Path(__file__).resolve().parents[1]
BOOK = HERE.parent
RUNNABLE = {
    11: "`scripts/ch11_trace.py --endpoint URL --model NAME --runs 20`",
    19: "`scripts/ch19_compare.py --endpoint URL --model NAME` for §19.6; add `--variant planner` for §19.8",
}
PENDING = "pending: code in `listings/`, experiment script not yet written"
START, END = "<!-- status:start -->", "<!-- status:end -->"


def main() -> None:
    rows = [r for r in csv.DictReader(open(BOOK / "build" / "verify_inventory.tsv"),
                                      delimiter="\t") if r["category"] == "measure"]
    toc = (BOOK / "00_TABLE_OF_CONTENTS.md").read_text()
    titles = {int(m.group(1)): m.group(2)
              for m in re.finditer(r"^### Chapter (\d+)\. (.+?) · ", toc, re.M)}
    by = collections.Counter(int(r["file"][2:]) for r in rows if r["file"].startswith("ch"))
    lines = [f"{len(rows)} measurement markers remain.", "",
             "| Chapter | Markers | How to reproduce |", "|---|---|---|"]
    lines += [f"| {n}. {titles.get(n, '')} | {by[n]} | {RUNNABLE.get(n, PENDING)} |"
              for n in sorted(by)]
    doc = (HERE / "REPRODUCING.md").read_text()
    table = START + "\n" + "\n".join(lines) + "\n" + END
    if START in doc:
        doc = re.sub(re.escape(START) + ".*?" + re.escape(END), table, doc, flags=re.S)
    else:
        doc = doc.rstrip() + "\n\n" + table + "\n"
    (HERE / "REPRODUCING.md").write_text(doc)
    print(f"{len(rows)} markers in {len(by)} chapters")


if __name__ == "__main__":
    main()
