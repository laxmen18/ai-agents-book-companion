class GraphExecutor:
    ...

    def admit(self, ready: list[Node], g: TaskGraph, gs: GraphState) -> list[Node]:
        """Bounded three ways. The per-run cap is what stops a 400-node
        fan-out from consuming every worker."""
        slots = min(self.deps.pool.free_slots(),
                    self.cfg.max_parallel_per_run - len(gs.in_flight))
        # A run near its budget should not start eight more expensive nodes.
        left = self.cfg.budget_usd - gs.spent_usd - sum(
            g.nodes[i].est_cost_usd for i in gs.in_flight)
        admitted = []
        for node in ready[:max(slots, 0)]:
            if node.est_cost_usd > left:
                if not gs.in_flight and not admitted:
                    gs.stopped = (f"budget: {node.id} is estimated at "
                                  f"${node.est_cost_usd:.2f} and ${max(left, 0):.2f} is left")
                break
            left -= node.est_cost_usd
            admitted.append(node)
        return admitted

    def start(self, nodes: list[Node], g: TaskGraph, gs: GraphState) -> None:
        """After the caller's commit. A subagent node becomes a child run,
        and the parent holds no worker while it runs (section 40.5)."""
        for node in nodes:
            if node.tool == SUBAGENT:
                spawn_child(node, gs, self.deps)
            else:
                self.deps.pool.submit(node, partial(run_node, node, gs, self.deps))

    # In the repository; none is over fifteen lines.
    def harvest(self, g: TaskGraph, gs: GraphState) -> list[tuple[str, Outcome]]: ...
        # pool results, and children that have finished
    def record(self, g: TaskGraph, gs: GraphState, node_id: str, outcome: Outcome) -> None: ...
        # log it; index pure work under its key
    def mutate(self, g: TaskGraph, gs: GraphState, m: GraphMutation) -> None: ...
        # apply_mutation, or log the refusal
    def pass_complete(self, g: TaskGraph, gs: GraphState, nid: str) -> bool: ...
        # every leaf under nid is done, and nobody has judged it
    def stop(self, g: TaskGraph, gs: GraphState, nid: str, reason: str) -> None: ...
        # failed, and its dependents skipped
    def repeats(self, node: Node, key: str, gs: GraphState) -> str: ...
        # an effect another run already had?
    def note(self, kind: str, **payload) -> None: ...
        # one event for this tick's commit
