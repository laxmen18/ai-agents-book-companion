path = search("format_address")[0]
src = read_file(path)
if "billing_address." in src and "if customer.billing" not in src:
    patch(path, guard_null_address(src))
    run_tests(["tests/test_addr.py"])
