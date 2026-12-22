git clone https://github.com/example/billing-service.git   # copy a repository
git switch -c fix-duplicate-refund       # start a new branch
git add refunds.py                       # choose the changed file to include
git commit -m "Refund only the later of two duplicate charges"
git push origin fix-duplicate-refund     # send the branch to the shared server
