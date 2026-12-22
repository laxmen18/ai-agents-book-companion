@dataclass
class Route:
    corpora: list[str]          # one or more; routing is not exclusive
    confidence: float

@dataclass
class Router:
    clf: Classifier                 # trained on logged queries and where the answer was
    abstain_below: float = 0.35     # under this, it does not know
    margin: float = 0.15            # closer than this, the top two are a tie

    def featurize(self, query: str) -> list[float]:
        return self.clf.embed(query)

    def route(self, query: str) -> Route:
        scores = self.clf.predict_proba(self.featurize(query))   # per corpus
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        top, second = ranked[0], ranked[1]
        if top[1] < self.abstain_below:                 # no idea
            return Route([c for c, _ in ranked[:3]], confidence=top[1])
        if top[1] - second[1] < self.margin:            # genuinely ambiguous
            return Route([top[0], second[0]], confidence=top[1])
        return Route([top[0]], confidence=top[1])
