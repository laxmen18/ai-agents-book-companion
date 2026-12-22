def position_bias(judge: PairwiseJudge, pairs: list[tuple[str, str, str]]) -> dict:
    # pairs: (question, answer_1, answer_2). Judge each pair in both orders.
    consistent, first_wins, n = 0, 0, 0
    for q, a1, a2 in pairs:
        v_ab = judge.compare(q, first=a1, second=a2)     # "first" | "second" | "tie"
        v_ba = judge.compare(q, first=a2, second=a1)
        n += 1
        same_winner = (v_ab == "first" and v_ba == "second") or \
                      (v_ab == "second" and v_ba == "first") or \
                      (v_ab == v_ba == "tie")
        consistent += same_winner
        first_wins += (v_ab == "first") + (v_ba == "first")
    return {"order_consistency": consistent / n,
            "first_position_rate": first_wins / (2 * n)}   # 0.5 means no bias

def verbosity_bias(judge: PointwiseJudge, items, padder) -> float:
    # padder adds content-free text: restatement, preamble, generic caveats.
    deltas = [judge.score(q, padder(a)) - judge.score(q, a) for q, a in items]
    return mean(deltas)                                    # 0 means no bias
