def policy_iteration(P, A, gamma=0.99):
    policy = {s: A[0] for s in P}
    while True:
        V = evaluate(P, policy, gamma)          # solve the linear system
        stable = True
        for s in P:
            best = max(A, key=lambda a: sum(p * (r + gamma * V[s2])
                                            for p, s2, r in P[s][a]))
            if best != policy[s]:
                policy[s], stable = best, False
        if stable:
            return V, policy
