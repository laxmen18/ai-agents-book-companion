    def _expand(self, node: MCTSNode) -> MCTSNode:
        action = node.untried.pop()
        state = self.apply(node.state, action)
        key = signature(state)
        if (existing := self.table.get(key)) is not None:
            # Two paths reached the same state. Link, do not duplicate: the
            # statistics already gathered there are valid for this path too.
            node.children.append(existing)
            self.transposition_hits += 1
            return existing
        child = MCTSNode(state=state, parent=node, action=action)
        child.untried = self.propose(state, n=self.branch)
        self.table[key] = child
        node.children.append(child)
        return child
