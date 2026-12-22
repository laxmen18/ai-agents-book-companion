DEGRADATION_LADDER = [
    ("branch_width", 4, 1),          # section 41.8: near-free, it was worth 5%
    ("consistency_samples", 5, 1),   # section 36.4: cuts cost ~5x
    ("model", "large", "medium"),    # the one users can feel
    ("max_steps", 40, 20),           # last resort: truncates hard tasks
]
