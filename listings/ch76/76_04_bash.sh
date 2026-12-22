#!/usr/bin/env bash
# ci/prompt-pipeline.sh: runs on any change under prompts/ or tools/schemas/
set -euo pipefail
changed=$(git diff --name-only origin/main...HEAD -- prompts/ tools/schemas/)
[ -z "$changed" ] && exit 0

python ci/check_prompts.py $changed                       # 1. static checks
python ci/render_diff.py $changed > rendered-diff.md      # 2. rendered diff for review

evalh replay --suite replay-core --changed $changed \
     --mode strict --report replay.md || divergence=1     # 3. replay tier, free

bump=$(python ci/version_bump.py $changed)                # patch | minor | major
if [ "$bump" = "patch" ] && [ "${divergence:-0}" = "1" ]; then
  echo "patch-level change diverged on replay: this is a minor change" >&2
  exit 1
fi
if [ "$bump" != "patch" ]; then                            # 4. live eval on declared suites
  suites=$(python ci/suites_for.py $changed)
  evalh run --suites "$suites" --paired-against released --seeds 3 \
       --budget-usd 250 --report eval.md
fi
gh pr comment "$PR_NUMBER" --body-file <(cat rendered-diff.md replay.md eval.md 2>/dev/null)
