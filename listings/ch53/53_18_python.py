with session.temporary() as tmp:          # reverted unconditionally on exit
    tmp.insert_after("src/billing/regions.py", line=213,
                     code='print(f"[dbg] region={customer.region!r} '
                          'keys={sorted(REGION_TIERS)}", file=sys.stderr)')
    out = shell.run(project.test_one(repro))
# The prints are gone; `out` is kept.
