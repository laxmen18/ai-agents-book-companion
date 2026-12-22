class HierarchicalPlanner:
    def __init__(self, model: str, registry, cfg: PlannerConfig):
        self.model, self.registry, self.cfg = model, registry, cfg
        self._probe_cache: dict[str, list[dict]] = {}

    def plan(self, goal: str, budget) -> TaskGraph:
        root = Node(id="n0", parent=None, kind="compound", goal=goal,
                    est_steps=self.cfg.primitive_step_threshold + 1)   # unknown: probe
        g = self._graph = TaskGraph(nodes={root.id: root}, root=root.id)
        self._expand(g, root, depth=0)
        self._estimate(g)
        problems = verify_plan(g, self.registry, budget)          # section 32.6
        if problems:
            g = self._repair(g, problems, budget)                 # one round
        return g

    def _expand(self, g: TaskGraph, node: Node, depth: int) -> None:
        if node.kind == "primitive" or \
                not should_decompose(node, self, depth, self.cfg):     # section 32.5
            self._make_primitive(g, node)
            return
        children = []
        for spec in self._decompose(node, g, depth):
            child = Node(id=g.new_id(), parent=node.id,
                         kind="compound" if spec.get("may_decompose") else "primitive",
                         goal=spec["goal"],
                         tool=spec.get("tool"), args=spec.get("args", {}),
                         consumes=spec.get("consumes", []),
                         produces=[Artifact(**a) for a in spec.get("produces", [])],
                         depends_on=[g.resolve(d) for d in spec.get("after", [])],
                         done_when=(criterion_from(spec.get("done_when"))
                                    or Criterion.model_says()),
                         est_steps=spec.get("est_steps", 1))
            children.append(g.add(child))
        for child in children:          # only now, so that each decomposition
            self._expand(g, child, depth + 1)       # sees what its siblings produce

    def _decompose(self, node: Node, g: TaskGraph, depth: int) -> list[dict]:
        cached = self._probe_cache.pop(node.id, None)
        if cached is not None:
            return cached                       # the section 32.5 probe, reused
        strategy = self._choose_strategy(node, depth)             # section 32.2
        out = parse_json(ask(
            DECOMPOSE_PROMPT, model=self.model,
            goal=node.goal,
            strategy=strategy,
            available_tools=self.registry.summary(),
            ancestors=[a.goal for a in g.ancestors(node.id)],     # for coherence
            sibling_artifacts=g.artifacts_in_scope(node.id),
        ).message.content)
        return out["subtasks"]

    def _make_primitive(self, g: TaskGraph, node: Node) -> None:
        """A leaf must name a tool and a completion criterion, or it is
        section 32.7's phantom."""
        node.kind = "primitive"
        if node.tool is not None:
            return                              # its parent's decomposition named it
        spec = parse_json(ask(PRIMITIVE_PROMPT, model=self.model,
                              goal=node.goal,
                              tools=self.registry.summary()).message.content)
        node.tool, node.args = spec["tool"], spec.get("args", {})
        if not node.produces and spec.get("produces"):
            node.produces = [Artifact(**a) for a in spec["produces"]]
        node.done_when = criterion_from(spec.get("done_when")) or node.done_when
