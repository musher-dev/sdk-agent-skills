# When something is off

Look in this order: the collector's log, then **Data quality** on the CI pipeline page, then the panel. The log has a
line for each pass, such as `OWNER/NAME: 32 runs new or changed, 50 read in full, 6 logs read, 2 failed tests named, 19 pull requests`.

## The collector does not start or stops

Run it with `--check`: it tests each thing it needs and names what is missing.

| It says | Do |
| --- | --- |
| `cannot read the repository … 404` | The token does not cover that repository, or its name is wrong. GitHub answers 404, not 403, for a private repository a token cannot see |
| `cannot read its workflow runs … 403`, or `its pull requests` | The token lacks "Actions: read" or "Pull requests: read", or an owner has not approved it yet |
| `401 Bad credentials` | The token was mistyped or has expired. Make a new one |
| `is called … now; change CI_REPOSITORIES` | The repository was renamed. Use its new name. Its old rows stay under the old name |
| `the database did not answer` | Host, port, network or password. A password with `@`, `/` or `#` must be percent-encoded in the URL |
| `its user may not make tables` | Make the collector's role the owner of the database (`references/collector.md`, The two database roles) |
| `the database has no role …` | Create the role that `CI_READER_ROLE` names, or leave the setting out |
| `another collector is writing to this database` | Normal for a minute while one container replaces another. If it stays, two are running: stop one |

## The collector runs, but the pages are wrong

| You see | Why, and what to do |
| --- | --- |
| Every panel is empty | The first pass has not finished, or the menus name another repository or workflow |
| `permission denied for view …` | Grafana's role was not granted anything. Set `CI_READER_ROLE` to its name and restart the collector |
| "Data age" is amber or red | The collector stopped, its token expired, or the hour's calls ran out: its log says which |
| "Runs still to read" does not fall | CI makes more runs than the token's hour can read. Lower `CI_RATE_FLOOR` if nothing else uses the token, or set a nearer `CI_SINCE` |
| "Days GitHub counts differently" is above 0 | The first copy is not complete, or runs were deleted on GitHub after they were copied. It is checked once a day |
| "Missing run numbers" is above 0 | Usually runs that someone deleted on GitHub. Open the workflow on GitHub on that day: if GitHub does not list them either, the copy is right |
| "Runs that cannot be read" is above 0 | GitHub refused their jobs. "Problems" has its answer for each |
| "Stuck runs" is above 0 | GitHub has not finished a run a day after it was created. Cancel it on GitHub |
| A repository's "Data age" turned red after another one was added | Its name dropped out of `CI_REPOSITORIES`, or the new token does not cover it. The log names the repositories the collector copies |
| "Tests that fail most" is empty, though jobs fail | They failed at another step, such as a build or a linter: "Where jobs fail" names it |
| A row in "Tests that fail most" starts with "Step:" | A step that runs tests failed, and its log names no test. Open the job: the tool crashed before a test ran, or a coverage floor was missed. If a test did fail there, the tool is not in the table in `references/collector.md`, Tests from the logs, which says what to do |
| A job that runs tests is not in "Tests per job, per day" | Its log names no total: Go without `-v` and Gradle without test logging don't (the same page). Else its last three days' logs named none, and it is asked again within a week. Today's count comes tomorrow |
| The page has no Tests row at all | It was made with an older version of the skill (`SKILL.md`, Updating it) |
| "Problems" lists "Logs GitHub refuses" | The token may not read jobs' logs. It needs "Actions: read" on this repository; a classic token needs `repo` for a private one. The collector tries again a day later |
| Each shard is a job of its own | `CI_SHARD_PATTERN` does not match the team's names (`references/collector.md`, Settings) |
| Releases count as changes | Set `CI_RELEASE_BRANCH_PATTERN` or `CI_RELEASE_COMMIT_PATTERN` |
| "Each run" shows only "Err" | The panel lost its `pluginVersion` (`references/dashboards.md`, Adapting the pages) |

A changed pattern applies to the runs read from then on. To apply it to the whole history, stop the collector, drop its
tables, and start it again:

```sql
DROP TABLE ci_state, ci_workflows, ci_runs, ci_run_attempts, ci_jobs, ci_steps, ci_pull_requests,
  ci_github_run_counts, ci_test_failures CASCADE;
```

Ask the user first. It copies back only what GitHub still has, from `CI_SINCE` on: older history is lost for good.

## On Musher

| You see | Why, and what to do |
| --- | --- |
| The deploy is refused, or `Container image could not be pulled` | The image is private and Musher has no login for `ghcr.io` (`references/grafana-on-musher.md`, Let Musher pull the image) |
| The deployment is live, but its address answers 404 `unknown_host` for more than a few minutes | Roll it out once more: `manage_deployment(action=update_deployment)` with `refresh` `["IMAGES"]`. The database is down meanwhile |
| Lines of the database's log marked ERROR that only report a start or a checkpoint | Normal: PostgreSQL writes its whole log to the error stream |
| A colleague is told they have no access | **Allowed viewers** admits only those who can change the app (`references/grafana-on-musher.md`, Make the first admin) |

## Publishing the pages fails

| It says | Do |
| --- | --- |
| `redirects to …` | A sign-in page stands before Grafana. Let requests with a service account's token through |
| `401 … the token is wrong or has expired` | Make a new service account token |
| `403 … needs the Editor role` | Give the service account the Editor role |
| `Grafana has no PostgreSQL data source` | Add one that signs in as the role that only reads |
| `choose a data source with --source` | Pass the one that reads the collector's database |
| `the database has no OWNER/NAME yet` | Add it to `CI_REPOSITORIES`, or wait for the collector's first pass over it |
| `this Grafana has CI pages already` | Use those: they have a repository menu (`references/dashboards.md`, Publishing them) |
| `already there, left as it is` | Not an error. Open the address it gives. To publish a changed page, pass `--replace` |
| `has no workflow called …` | Use the workflow's name as GitHub shows it, not its file name. The message lists them |
| `Grafana has another page at /d/…` | Another page has this address. Change `uid` in both files, or pass `--replace` if it may go |
