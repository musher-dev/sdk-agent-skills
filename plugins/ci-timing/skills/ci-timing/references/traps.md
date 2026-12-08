# Traps

What GitHub's answers make awkward, how the bundled collector handles each, and the source for each. Where GitHub
documents only part of a behaviour, the rest is marked **observed**: seen in real runs' API answers, not promised by
GitHub. Re-check an observed behaviour against a fresh run of the adopter's repository before relying on it.

## Contents

- [A script-cancelled run](#a-script-cancelled-run)
- [Re-runs re-list earlier jobs](#re-runs-re-list-earlier-jobs)
- [Composite actions are one step](#composite-actions-are-one-step)
- [Whole-second timestamps and overlapping steps](#whole-second-timestamps-and-overlapping-steps)
- [No needs in the API](#no-needs-in-the-api)
- [workflow_run is the wrong trigger](#workflow_run-is-the-wrong-trigger)
- [Forks and Dependabot get a read-only token](#forks-and-dependabot-get-a-read-only-token)
- [Artifacts need sign-in and expire](#artifacts-need-sign-in-and-expire)
- [Job summaries are capped](#job-summaries-are-capped)

## A script-cancelled run

Some repositories cancel the whole run as soon as one job fails, from a step in that job (`gh run cancel`, say), to
stop paying for the rest. GitHub then re-evaluates every running job's and step's `if:` and stops those that don't
evaluate true ([workflow cancellation](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation)).
**Observed:** the job that failed and cancelled the run is reported with the conclusion `cancelled`, not `failure`,
and its failed step keeps the conclusion `failure`.

The collector counts a `cancelled` job with a failed step as failed, and names it the run's culprit; a run with such a
job failed, rather than being cancelled.

## Re-runs re-list earlier jobs

Re-running failed jobs, or one job, also re-runs the jobs that depend on them, and "jobs that aren't included keep
their outputs from the previous attempt"; a run can be re-run up to 30 days after it started
([re-running workflows and jobs](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)).
The jobs API's `filter=latest` "returns jobs from the most recent execution of the workflow run", and `filter=all`
also those "from old executions" ([workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs)).
**Observed:** `filter=latest` lists the jobs that were not re-run too, with the new attempt's `created_at` and the
times they ran with before, so they start before they were created.

The collector marks such a job as carried from an earlier attempt: it never queued and adds no machine time to this
attempt, and its earlier time counts under "job time of earlier attempts". Re-run cost shows there.

## Composite actions are one step

A composite action collects "a series of workflow job steps into a single action", run as a single job step
([creating a composite action](https://docs.github.com/en/actions/tutorials/create-actions/create-a-composite-action)),
and the jobs API's step has no `uses` field ([workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs)).
**Observed:** the API lists the composite action as one step, under the calling step's name (and a `Post <name>` step
for its cleanup); its inner steps are not listed.

So the calling step's name decides the phase of everything inside. Name it for what most of its time does
(`Install the pinned tools`), and if its inner steps span phases that matter, move the slow ones out into the job.
The step-name check still checks the inner steps' names, which show in the log.

## Whole-second timestamps and overlapping steps

The API types `started_at` and `completed_at` only as `date-time`
([workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs)). **Observed:** they are whole seconds, so a
one-second step can read as 0 or 2 seconds, and a step can start before the previous one ended. A step that starts a
background process ends before that process does, so its time lands on whichever step waits for it.

The collector sorts a job's steps by start, and counts each only for the seconds no earlier step of its job covered;
the page counts overlapping steps under Data quality. Don't read a difference of a second or two as a change.

## No needs in the API

The jobs API has no `needs` ([workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs)). The collector
infers the critical path from times: a job's `created_at` is when its needs were met, so the job before it on the path
is the one that finished last by then. **Observed:** a job's `created_at` is when it was queued, after the jobs it
needs. A job that waits for something other than a job (an environment's approval, a concurrency group) shows that
wait as "waited on the job before".

## workflow_run is the wrong trigger

A separate workflow triggered by `workflow_run` looks like a natural home for a report, and its `workflows:` filter
accepts glob patterns
([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)). Don't use it:

- It "will only trigger a workflow run if the workflow file exists on the default branch", so a pull request that
  adds or changes the report can't test itself
  ([events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)).
- It occurs when a run "is requested or completed", once per run, so a commit with several workflows reports several
  times.
- It "is able to access secrets and write tokens, even if the previous workflow was not", and GitHub warns that
  running untrusted code on it "may lead to security vulnerabilities" (same page).
- zizmor's `dangerous-triggers` audit flags `workflow_run` and `pull_request_target`
  ([zizmor audits](https://docs.zizmor.sh/audits/#dangerous-triggers)).

A job inside the pull request's own workflow has none of these problems.

## Forks and Dependabot get a read-only token

"The `GITHUB_TOKEN` has read-only permissions in pull requests from forked repositories", and "workflows triggered by
Dependabot pull requests are treated as though they are from a forked repository"
([events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)).
Dependabot's docs say the same: such workflows "get a `GITHUB_TOKEN` with read-only permissions" by default
([troubleshooting Dependabot on GitHub Actions](https://docs.github.com/en/code-security/dependabot/troubleshooting-dependabot/troubleshooting-dependabot-on-github-actions)).

Reading runs and jobs still works; posting the comment doesn't. `sticky_comment.py` prints a notice and succeeds, and
the report is on the run's summary page. Don't fix this with `pull_request_target` or a secret token.

## Artifacts need sign-in and expire

The upload's `artifact-url` works only for a signed-in user (with read access to the repository), and only until the
artifact expires or is deleted ([upload-artifact README](https://github.com/actions/upload-artifact),
[downloading workflow artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)).
"By default, GitHub stores build logs and artifacts for 90 days" (same page); `retention-days` shortens it. Artifact
storage counts against the account's Actions storage
([limits](https://docs.github.com/en/actions/reference/limits)).

So the comment carries the headline numbers itself, and the page is the detail. For history beyond retention, keep
`ci-timing.json` somewhere that lasts (`reading-the-report.md`).

## Job summaries are capped

Each step's job summary is limited to 1 MiB; a larger upload fails with an error annotation, without failing the
step, and at most 20 step summaries show per job
([workflow commands](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands)). Put
`ci-timing/comment.md` there, not the page.
