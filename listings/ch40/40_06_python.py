@dataclass
class LoopGuard:
    max_iterations: int = 5
    max_total_cost_usd: float = 2.0
    require_progress_every: int = 2     # iterations without progress before stopping

    def check(self, node_id: str, gs: GraphState) -> str | None:
        st = gs.loop_state[node_id]
        if st.iterations >= self.max_iterations:
            return f"{node_id}: iteration cap ({self.max_iterations})"
        if st.cost_usd >= self.max_total_cost_usd:
            return f"{node_id}: cost cap (${self.max_total_cost_usd})"
        if st.iterations_without_progress >= self.require_progress_every:
            return f"{node_id}: no progress in {self.require_progress_every} iterations"
        return None
