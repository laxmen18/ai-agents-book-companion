@dataclass
class MCTSNode:
    state: Any
    parent: "MCTSNode | None"
    action: Any | None            # the action that produced this state
    children: list["MCTSNode"] = field(default_factory=list)
    untried: list[Any] | None = None     # sampled lazily; section 33.1.2
    visits: int = 0
    value_sum: float = 0.0

    @property
    def q(self) -> float:
        return self.value_sum / self.visits if self.visits else 0.0

    def uct(self, c: float) -> float:
        if self.visits == 0:
            return float("inf")                  # try everything once
        return self.q + c * math.sqrt(math.log(self.parent.visits) / self.visits)


class MCTS:
    def __init__(self, propose, apply_action, evaluate, c: float = 1.41,
                 branch: int = 4, budget_nodes: int = 200):
        self.propose = propose            # state -> list[action]; a model call
        self.apply = apply_action         # (state, action) -> state
        self.evaluate = evaluate          # state -> float in [0, 1]
        self.c, self.branch = c, branch
        self.budget = budget_nodes

    def search(self, root_state) -> Any:
        root = MCTSNode(state=root_state, parent=None, action=None)
        root.untried = self.propose(root_state, n=self.branch)

        for _ in range(self.budget):
            node = self._select(root)
            if node.untried:
                node = self._expand(node)
            value = self.evaluate(node.state)         # section 33.5.3
            self._backpropagate(node, value)

        # The MOST VISITED child, not the highest value. A child visited
        # twice with q=0.9 is noise; one visited 60 times with q=0.7 is a
        # finding. This choice matters more than the exploration constant.
        best = max(root.children, key=lambda ch: ch.visits)
        return best.action

    def _select(self, node: MCTSNode) -> MCTSNode:
        while not node.untried and node.children:
            node = max(node.children, key=lambda ch: ch.uct(self.c))
        return node

    def _expand(self, node: MCTSNode) -> MCTSNode:
        action = node.untried.pop()
        child = MCTSNode(state=self.apply(node.state, action),
                         parent=node, action=action)
        child.untried = self.propose(child.state, n=self.branch)
        node.children.append(child)
        return child

    def _backpropagate(self, node: MCTSNode | None, value: float) -> None:
        while node is not None:
            node.visits += 1
            node.value_sum += value
            node = node.parent
