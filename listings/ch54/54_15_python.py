claims = deps.model.atomize(summary)                      # section 50.5.1
for c in claims:
    if not deps.verify.diff_supports(c, final_diff):
        summary = deps.model.revise(summary, unsupported=c)
