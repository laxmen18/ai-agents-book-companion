    def search_batched(self, root_state, goal: str, batch: int = 8) -> Any:
        root = ...
        while self.expansions < self.budget:
            frontier = [self._expand(self._select(root))
                        for _ in range(batch)]          # batch expansions
            for value, node in score_batch(frontier, goal):   # ONE evaluation call
                self._backpropagate(node, value)
        return max(root.children, key=lambda ch: ch.visits)
