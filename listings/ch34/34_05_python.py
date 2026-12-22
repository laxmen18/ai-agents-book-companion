def evaluate(P, policy, gamma, theta=1e-10):
    """V^pi, by iterating the (linear) policy-evaluation equation. For a
    small S you could solve it directly with linear algebra; iterating is
    simpler and the difference does not matter below a few hundred states."""
    V = {s: 0.0 for s in P}
    while True:
        delta = 0.0
        for s in P:
            a = policy[s]
            v_new = sum(p * (r + gamma * V[s2]) for p, s2, r in P[s][a])
            delta = max(delta, abs(V[s] - v_new))
            V[s] = v_new
        if delta < theta:
            return V
