import itertools
import numpy as np

def win_matrix(agents: list[Agent], env, n_games: int = 50) -> np.ndarray:
    """W[i, j] = fraction of games agent i wins against agent j."""
    k = len(agents)
    W = np.full((k, k), 0.5)
    for i, j in itertools.combinations(range(k), 2):
        wins = sum(env.play(agents[i], agents[j], seed=s).winner == i
                   for s in range(n_games))
        W[i, j] = wins / n_games
        W[j, i] = 1 - W[i, j]
    return W

def cycles(W: np.ndarray, margin: float = 0.1) -> list[tuple[int, int, int]]:
    """Triples where i beats j, j beats k, and k beats i, each by a clear margin."""
    beats = W > 0.5 + margin
    k = len(W)
    return [(i, j, m) for i, j, m in itertools.permutations(range(k), 3)
            if beats[i, j] and beats[j, m] and beats[m, i] and i < min(j, m)]
