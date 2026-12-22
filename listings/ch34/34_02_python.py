def value_iteration(P, A, gamma=0.99, theta=1e-8):
    V = {s: 0.0 for s in P}
    while True:
        delta = 0.0
        for s in P:
            v_old = V[s]
            V[s] = max(sum(p * (r + gamma * V[s2]) for p, s2, r in P[s][a])
                       for a in A)
            delta = max(delta, abs(v_old - V[s]))
        if delta < theta:                     # section 34.2.6 says this halts
            break
    policy = {s: max(A, key=lambda a: sum(p * (r + gamma * V[s2])
                                          for p, s2, r in P[s][a]))
              for s in P}
    return V, policy
