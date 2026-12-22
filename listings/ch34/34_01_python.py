S = ["start", "found_candidate", "verified", "answered", "gave_up"]
A = ["search", "read", "answer", "ask_human"]

# P[s][a] -> list of (probability, next_state, reward)
P = {
 "start": {
   "search":    [(0.6, "found_candidate", -1), (0.4, "start", -1)],
   "read":      [(1.0, "start", -1)],                    # nothing to read yet
   "answer":    [(0.2, "answered", 10), (0.8, "answered", -20)],  # a guess
   "ask_human": [(1.0, "answered", 3)],                  # correct, but costly
 },
 "found_candidate": {
   "search":    [(1.0, "found_candidate", -1)],
   "read":      [(0.7, "verified", -1), (0.3, "start", -1)],
   "answer":    [(0.6, "answered", 10), (0.4, "answered", -20)],
   "ask_human": [(1.0, "answered", 3)],
 },
 "verified": {
   "search":    [(1.0, "verified", -1)],
   "read":      [(1.0, "verified", -1)],
   "answer":    [(0.95, "answered", 10), (0.05, "answered", -20)],
   "ask_human": [(1.0, "answered", 3)],
 },
 "answered": {a: [(1.0, "answered", 0)] for a in A},     # terminal
 "gave_up":  {a: [(1.0, "gave_up", 0)] for a in A},
}
