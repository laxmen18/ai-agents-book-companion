def test_routes_refund():
    # n runs, because one run tells you nothing about a stochastic system
    outcomes = [agent.run("I was charged twice") for _ in range(20)]
    routed = sum(o.tool == "escalate_to_billing" for o in outcomes)
    assert routed >= 18, f"routed correctly {routed}/20"     # a rate, not an equality
    assert all(o.parses() for o in outcomes)                 # a property, always true
