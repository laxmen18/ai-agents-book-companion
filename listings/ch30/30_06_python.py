REDUNDANCY_WEIGHT = {
    ("retrieved", "retrieved"):   1.0,
    ("retrieved", "trajectory"):  0.9,   # already seen it, mostly waste
    ("retrieved", "compacted"):   0.4,   # the summary is lossy; a re-read
                                         # of the original is often worth it
    ("task_restatement", "task"): 0.0,   # deliberate; section 30.3.4
}
