# The two pages

`assets/ci-pipeline.json` is the page to open first, and `assets/ci-job-detail.json` shows one job of it. Both read only
the views and tables in `scripts/schema.sql`, through one PostgreSQL data source.

## Contents

- [Looking first](#looking-first)
- [Publishing them](#publishing-them)
- [What each row answers](#what-each-row-answers)
- [How to read the numbers](#how-to-read-the-numbers)
- [Adapting the pages](#adapting-the-pages)
- [Adding a panel](#adding-a-panel)

## Looking first

```bash
python3 publish_dashboards.py --grafana https://grafana.example.com --find
```

It changes nothing. It lists the CI pages this Grafana has, the one each opens on, other pages whose title says CI or
GitHub Actions, and the repositories that each PostgreSQL data source holds. It sees what the token may see: if the user
knows a page that is not in the list, the token has no access to its folder.

## Publishing them

```bash
python3 publish_dashboards.py --grafana https://grafana.example.com \
  --repository OWNER/NAME --pr-workflow "CI" --pr-workflow "Lint" \
  ci-pipeline.json ci-job-detail.json
```

- `--pr-workflow` takes a workflow's *name*, not its file, and may be repeated. Choose the workflows that must pass
  before a merge. Name the main one first: the closed rows open on it.
- The script asks the data source for the repository and the workflows before it publishes, and stops if one is missing.
- `GRAFANA_TOKEN` is a [service account's token](https://grafana.com/docs/grafana/latest/administration/service-accounts/)
  with the Editor role. The user makes it in Grafana, under **Administration > Users and access > Service accounts**, and
  sets it in the shell that runs the script. Have them delete it afterwards, or give it an expiry date: by default it has
  none.
- `--source` names the data source when Grafana has several PostgreSQL ones, and `--folder` puts the pages in a folder.
- **Pages that are there stay as they are.** The script answers with their addresses, opened on `--repository`: that is
  all a second repository needs. It reads the data source that the pages read, unless `--source` names another.
- It stops if this Grafana has the pages at other addresses, because someone changed `uid`: those show every repository
  too. `--second-set` makes new ones all the same, for a team that asks for its own.
- `--replace` publishes a changed page at the same address, **over any change made to it in Grafana**, for everyone who
  uses it. Name the repository that the page opens on now (`--find` says which). Keep the changed JSON files in the
  repository, and change them there.

## What each row answers

**CI pipeline**

| Row | The question |
| --- | --- |
| Now | Is the default branch green, what is running, and is the data fresh? |
| Is the pipeline faster? | For one push: how long it waits, what it costs in machine minutes, how often it passes at the first try |
| What does one pull request cost? | The same over all of a pull request's pushes, and how many pushes it takes |
| What does CI cost in all? | Machine hours a day, by workflow and by result |
| What is slow | One workflow: a typical run job by job, the jobs that finish last, the slowest steps, the wait for a machine |
| What breaks | One workflow: which jobs fail and at which step, and the latest failed runs of all of them |
| Tests | Which tests fail most, which of them are flaky, and how many tests each job runs, day by day |
| Every workflow, and every kind of change | Each workflow in each stage, and pull requests by type |
| Data quality | Does the copy agree with GitHub? |

**CI job detail** has one job's run time, cost, failure rate, steps, results and runners, and one whole run job by job.
Click a job in "Every job" to open it.

Every panel explains itself: hover the "i" beside its title.

## How to read the numbers

- **Look at "Finishes last" before "Slowest steps".** Making a job faster shortens the wait only if runs wait for that
  job. A slow job beside a slower one costs machine time, not waiting time.
- **PR wait and machine minutes are different things.** Splitting a job into shards cuts the first and usually raises
  the second.
- **A tile compares the last 3 days with the rest of the range.** With few runs it jumps about. Choose a longer range,
  or read the trend, before saying that something got better.
- **"Machine minutes" is time, not money.** GitHub bills by machine type, and rounds in its own way.
- **Medians don't add up.** "Machine minutes per run, by job" uses means so that its parts do.
- **A flaky test** is one whose job passed when it was re-run. A test that a tool retries by itself and then passes does
  not fail the job, so it is not in the list, unless the tool is told to fail on it: with Playwright's
  `failOnFlakyTests` its message starts with "Passed on a retry".
- **"Tests per job, per day" counts what ran**, not what exists. A test that two jobs run counts twice, and a fall can
  mean that a job stopped running them. Tools that do not say how many ran are in `references/collector.md`, Tests from
  the logs.
- **A purple mark** along the bottom of a trend is a day on which a pull request that changed CI merged.

## Adapting the pages

Edit copies of the two JSON files, publish them, and look at the result. Once the pages are there, that takes
`--replace`. If several repositories share them, remove a panel only if none of them uses it.

| When | Do |
| --- | --- |
| Titles don't follow [Conventional Commits](https://www.conventionalcommits.org/) | Every change is `(none)`. Remove panel 37, "CI for each pull request, by kind", and leave the "Kind of change" menu on All |
| No chosen workflow runs on the default branch | "Main" and "Main green" stay empty. Remove panels 2 and 12 |
| The repository has no tests, or `CI_LOG_DAYS` is `0` | The Tests row stays empty. Remove panel 39 |
| The team uses other types of change | Add them to the list in the view `ci_run_facts`, in `schema.sql` |
| The team already has a page at `/d/ci-pipeline` | Change `uid` in both files, and the links from one to the other |

This removes panel 37, in an open or a closed row:

```bash
jq '.panels |= map(select(.id != 37) | if .panels then .panels |= map(select(.id != 37)) else . end)' \
  ci-pipeline.json > ci-pipeline.new.json
```

Keep `pluginVersion` on each panel. Without it Grafana 12 takes the "Each run" charts for an older kind and shows only
"Err".

## Adding a panel

Start from one of these. `schema.sql` explains each column.

| Read | One row is |
| --- | --- |
| `ci_run_facts` | A workflow run: `stage`, `change_type`, `outcome`, `wall_seconds`, `queue_seconds`, `machine_seconds` |
| `ci_job_facts` | One execution of one job: `family`, `shard`, `result`, `is_finisher`, `is_gate`, `passed_on_retry` |
| `ci_steps` | One step of one job |
| `ci_test_failure_facts` | One test that a failed job's log names: `holder`, `test`, `message`, `passed_on_retry` |
| `ci_test_counts` | How many tests one job ran on one day: `day`, `tier`, `tests`, `counted` |
| `ci_pull_requests` | A pull request |
| `ci_pushes(...)`, `ci_pull_request_costs(...)` | One push, or one merged pull request, over chosen workflows |

For example, how many runs a newer push replaced, a point a day:

```sql
SELECT date_trunc('day', r.created_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS "time",
  count(*) FILTER (WHERE r.outcome = 'superseded') AS "Replaced by a newer push"
FROM ci_run_facts AS r
WHERE r.repository = '$repository' AND $__timeFilter(r.created_at)
GROUP BY 1
ORDER BY 1
```

- Filter by `repository` in every query, and by time on `created_at` or `run_created_at`: the tables have an index for
  it.
- Leave out jobs that did not run (`ran`), and gates (`is_gate`) when you count failures: a gate fails because another
  job did.
- Check a new number against `gh run view <id> --json jobs` for one run before you publish it.
