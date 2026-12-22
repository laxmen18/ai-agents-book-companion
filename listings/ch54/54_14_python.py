summary = deps.model.describe(
    diff=final_diff.render(),                  # the ground truth
    journal=journal.render(),                  # the reasoning
    instruction="Describe ONLY what this diff does. If the journal claims "
                "something the diff does not show, say so explicitly.")
