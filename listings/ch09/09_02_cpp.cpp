// Apply a grammar mask to a logit vector in place, before softmax.
// allowed[t] is true if token t is a legal continuation in the current state.
// Called once per decoded token, so it sits on the hot path.
void apply_grammar_mask(float* logits, const bool* allowed, int vocab_size) {
    constexpr float NEG_INF = -std::numeric_limits<float>::infinity();
    for (int t = 0; t < vocab_size; ++t) {
        if (!allowed[t]) {
            logits[t] = NEG_INF;   // exp(-inf) == 0, so softmax gives it zero mass
        }
    }
}
