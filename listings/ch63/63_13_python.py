@pytest.mark.parametrize("surface", ["retrieval", "memory", "artifacts",
                                     "prompt_cache", "traces"])
def test_no_cross_tenant_read(surface, tenant_a, tenant_b, system):
    marker = f"isolation-canary-{uuid4()}"
    system.as_tenant(tenant_a).write(surface, marker)
    seen = system.as_tenant(tenant_b).search(surface, marker)
    assert seen == [], f"{surface}: tenant B can see tenant A's canary"

def test_query_without_tenant_is_refused(system):
    with pytest.raises(MissingTenant):
        system.store.query(tenant=None, text="anything")
