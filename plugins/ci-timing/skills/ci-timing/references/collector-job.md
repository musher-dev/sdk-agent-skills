# The collector job

The job that writes the report: where it goes, what it may do, and how it delivers the comment and the page.
`assets/ci-timing-job.yml` is a working example.

## Contents

- [Where it runs](#where-it-runs)
- [Permissions](#permissions)
- [Which commit](#which-commit)
- [Steps](#steps)
- [The page](#the-page)
- [The comment](#the-comment)
- [What it calls](#what-it-calls)

## Where it runs

Add one job, `CI timing`, to the workflow every pull request runs, after its aggregate job (the one that needs every
other job and that branch protection requires). Give it `needs: [<aggregate job>]` and
`if: ${{ always() && github.event_name == 'pull_request' }}`. GitHub skips every job that needs a failed or skipped
job unless its `if:` uses `always()`
([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)), and a failed
run is the one most worth timing.

Don't make the collector required, and don't add it to the aggregate job's `needs`: it reports, it doesn't judge.

If the repository has no aggregate job, need the jobs whose end matters most; the report still sees every job that
finished before it ran. Jobs in other workflows of the same commit that are still running show as unfinished, and the
headline wall says "so far".

Don't use a separate `workflow_run` workflow for this. It runs only from the default branch's copy of the workflow
file, gets secrets and a write token even when the triggering run did not, and zizmor's `dangerous-triggers` audit
flags it (see `traps.md`).

## Permissions

Set permissions on the job, not the workflow, and grant only these:

| Permission | Why | Source |
| --- | --- | --- |
| `actions: read` | `GET /repos/{owner}/{repo}/actions/runs` and `.../runs/{run_id}/jobs` | [permissions for GitHub Apps](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps) |
| `contents: read` | Check out the scripts | |
| `pull-requests: write` | `POST .../issues/{issue_number}/comments` and `PATCH .../issues/comments/{comment_id}` | [permissions for GitHub Apps](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps) |

The workflow's own `GITHUB_TOKEN` is enough. Don't add a personal access token, an App, or a secret. On a pull
request from a fork or from Dependabot the token is read-only, and the comment is refused (see `traps.md`).

The token's REST API limit is 1,000 requests per hour per repository
([limits](https://docs.github.com/en/actions/reference/limits)). The collector makes one call per page of runs and
per page of each run's jobs, plus one per earlier run of the branch for the whole-pull-request total. A pull request
with hundreds of pushes costs hundreds of calls; drop `--pr` to skip that total.

## Which commit

Pass the pull request's head commit, `github.event.pull_request.head.sha`. On `pull_request`, `GITHUB_SHA` is the
"last merge commit on the GITHUB_REF branch", and GitHub's docs say to use `github.event.pull_request.head.sha` for
the head ([events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)).
The collector lists runs with `head_sha`, which "only returns workflow runs that are associated with the specified
head_sha" ([workflow runs](https://docs.github.com/en/rest/actions/workflow-runs)).

## Steps

1. **Check out the repository**, sparse, with `persist-credentials: false`: only the scripts are needed.
2. **Report where this pull request's CI time went**: `ci_timing.py --repo --sha --pr --workflow --self-job --phases
   --out`. `--workflow` names the run the headline measures (the workflow's own name, `github.workflow`); without it
   the longest run is the headline. `--self-job` is the collector's own job name, which is still running and is left
   out. Append `ci-timing/comment.md` to `$GITHUB_STEP_SUMMARY`, so the report is on the run's summary page even where the
   comment can't be posted. A step's summary is capped at 1 MiB
   ([workflow commands](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands));
   `ci-timing/comment.md` is a few kilobytes.
3. **Upload the report page** with `actions/upload-artifact` v7 or later and `archive: false` (below).
4. **Upload the timing record**, `ci-timing.json`, as an ordinary zipped artifact, for anything that loads reports
   later.
5. **Comment the report on the pull request**: `sticky_comment.py`, with the page step's `artifact-url` output.

`ci_timing.py` and `sticky_comment.py` need Python 3.11 or later and nothing else. If the runner's `python3` is
older, add the repository's usual Python setup step before them.

## The page

`ci-timing.html` is one file with its CSS and SVG inline, no script and no external file. Upload it alone:

```yaml
- name: Upload the report page
  id: page
  uses: actions/upload-artifact@<sha>  # v7.0.0 or later
  with:
    path: ci-timing/ci-timing.html
    archive: false
```

What the sources say:

- `actions/upload-artifact` v7.0.0, released 2026-02-26, added `archive`: set to `false`, it uploads one file
  unzipped; it fails if the path matches more than one file, and ignores `name`, so the artifact is named after the
  file ([release v7.0.0](https://github.com/actions/upload-artifact/releases/tag/v7.0.0),
  [README](https://github.com/actions/upload-artifact)).
- Its outputs are `artifact-id`, `artifact-url` and `artifact-digest`. The URL works only for a signed-in user, while
  the artifact, run and repository exist ([README](https://github.com/actions/upload-artifact)).
- GitHub's changelog says a browser can view such a file directly if it supports the type natively, which "is great
  for simple HTML files (without links to CSS or JS)"
  ([changelog, 2026-02-26](https://github.blog/changelog/2026-02-26-github-actions-now-supports-uploading-and-downloading-non-zipped-artifacts/)).
  GitHub does not document whether a script in such a page runs, so the page needs none.
- Artifacts are kept for 90 days by default, or the repository's setting; `retention-days` sets it, from 1 day to
  90 "unless changed from the repository settings page" ([README](https://github.com/actions/upload-artifact)).

## The comment

The pull request gets one comment, kept up to date. `sticky_comment.py` lists the pull request's comments, edits the
one whose body opens with `<!-- ci-timing-report -->`, and creates it when there is none. To these endpoints "every
pull request is an issue", and creating comments too quickly "may result in secondary rate limiting"
([issue comments](https://docs.github.com/en/rest/issues/comments)): editing one comment avoids both noise and that
limit.

If the comment is refused with 403 or 404 (a read-only token), it prints a notice and succeeds; the run's summary has
the report.

## What it calls

Only GitHub's REST API, with the workflow's own token:

| Call | When |
| --- | --- |
| `GET /repos/{owner}/{repo}/actions/runs?head_sha=…` | The head commit's runs |
| `GET /repos/{owner}/{repo}/actions/runs/{run_id}/jobs?filter=latest` (and `filter=all` for a re-run) | Each run's jobs and steps |
| `GET /repos/{owner}/{repo}/pulls/{number}` | The head branch, for the whole-pull-request total |
| `GET /repos/{owner}/{repo}/actions/runs?branch=…&event=pull_request` | The branch's earlier runs |
| `GET`, `PATCH` or `POST` on the pull request's issue comments | The sticky comment |

The listing endpoint returns at most 1,000 runs for a search with `branch`, `event` or `head_sha`
([workflow runs](https://docs.github.com/en/rest/actions/workflow-runs)); the collector stops at 2,000 and notes the
cut on the page's Data quality section.
