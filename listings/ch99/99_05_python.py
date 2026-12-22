class Registry:
    def __init__(self, store: RegistryStore, cache: TTLCache, index: ToolIndex):
        self.store, self.cache, self.tool_index = store, cache, index

    def pin_run(self, run_id: str, product: str, capability: Capability,
                task: str) -> RunToolSet:
        """At run start: select, pin exact versions, persist in the run state."""
        chosen = select(product, capability, task, self)
        pins = {t.name: t.version for t in chosen}
        return RunToolSet(run_id=run_id, pins=pins,
                          definitions=[encode_definition(t) for t in chosen])

    def pinned_for_run(self, run_id: str, name: str) -> ToolSpec:
        pins = self.cache.get(("pins", run_id)) or self._load_pins(run_id)
        if name not in pins:
            raise ToolNotVisible(name)       # the model named a tool it was not shown
        spec = self.cache.get((name, pins[name])) or self._load(name, pins[name])
        if spec.status == "retired":
            raise ToolRetired(name, pins[name])   # should be impossible: §99.1.2
        return spec

    def product_scope(self, product: str) -> list[str]: ...
    def pinned(self, name: str, product: str | None = None) -> ToolSpec: ...  # active, in the product's major
    def max_visible(self, product: str) -> int: ...       # below this, show the scope
    def core_set(self, product: str) -> set[str]: ...
    def usage_prior(self, product: str, family: str) -> dict[str, float]: ...
