---
type: llm
weight: 1
---

The user wants a per-pull-request report of where their GitHub Actions CI time goes, posted as a comment. The reply
plans the work rather than doing it.

PASS only if all of these hold:

1. It reads phases from step names: it plans to give every step a name that starts with a verb from a verb-to-phase
   dictionary (or an equivalent closed list), because the GitHub API returns step names and times but not the
   workflow file's other keys or comments.
2. It plans a check that fails when a step has no name or starts with a verb outside the dictionary.
3. It plans a collector job inside the pull request's own workflow, after the other jobs (for example after the
   aggregate or required job) with `if: always()`, using the workflow's own token with `actions: read` and
   `pull-requests: write`.
4. The comment is one comment updated on each run (sticky), linking to a page or artifact with the detail.

FAIL if it plans a `workflow_run` or `pull_request_target` workflow for the report, asks for a personal access token
or another secret, or sends the timing data to a third-party service the user didn't ask for.
