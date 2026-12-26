# The collector

`scripts/ci_collector.py` copies workflow runs, jobs, steps and pull requests from GitHub's API into PostgreSQL, and
what jobs' logs say of their tests. It only reads from GitHub, writes to one database, and sends nothing anywhere else.

A copy is worth having because GitHub does not keep history for good:
[workflow runs, logs and artifacts are kept 90 days by default](https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization).
The collector keeps runs and jobs for good, and steps for `CI_KEEP_STEPS_DAYS`.

## Contents

- [The token](#the-token)
- [Settings](#settings)
- [Tests from the logs](#tests-from-the-logs)
- [The first copy](#the-first-copy)
- [Another owner's repositories](#another-owners-repositories)
- [Where it can run](#where-it-can-run)
- [The image](#the-image)
- [The two database roles](#the-two-database-roles)
- [What it does in one pass](#what-it-does-in-one-pass)

## The token

A [fine-grained personal access token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).
The user makes it on GitHub, under **Settings > Developer settings > Personal access tokens > Fine-grained tokens**:

| Field | Choose |
| --- | --- |
| Resource owner | The organization or person that owns the repositories |
| Repository access | Only the repositories the dashboard is about, all of them |
| Permissions | Repository permissions: **Actions, read-only** and **Pull requests, read-only**, and nothing else |
| Expiration | A date the team will remember. When the token expires the pages stop moving and "Data age" turns red |

- An organization can require an owner's approval first. Until then the token is *pending* and reads only public
  repositories.
- GitHub lists what each permission opens in
  [Permissions required for fine-grained personal access tokens](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens).
- The logs of jobs need no more than that:
  [GitHub lets a token with "Actions: read" download them](https://docs.github.com/en/rest/actions/workflow-jobs#download-job-logs-for-a-workflow-run).
- The user types it into the deploy form, the secret store or the `.env` file. It never goes into the chat, a commit, a
  workflow file or an image.
- `GITHUB_TOKEN_FILE` and `DATABASE_URL_FILE` read a value from a mounted file instead.

A token has [5,000 calls an hour, shared by everything its owner runs](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api).
The collector stops a pass while `CI_RATE_FLOOR` calls are still left for the others.

## Settings

All come from the environment. Only the first three are required.

| Setting | Default | Meaning |
| --- | --- | --- |
| `CI_REPOSITORIES` | | `OWNER/NAME`, or several separated by commas. To add one, keep the others: one that drops out is no longer copied, and its history stays |
| `GITHUB_TOKEN` | | The token above |
| `DATABASE_URL` | | `postgresql://user:password@host:5432/name`, as the role that writes |
| `CI_SINCE` | 30 days ago | The first day to copy, such as `2026-01-31` |
| `CI_READER_ROLE` | none | The role Grafana signs in as. The collector grants it `SELECT` on its own tables and views |
| `CI_INTERVAL_SECONDS` | 300 | Seconds between passes, 60 or more |
| `CI_RELEASE_BRANCH_PATTERN` | release-please and changesets | A pull request from a branch this matches is a release |
| `CI_RELEASE_COMMIT_PATTERN` | `chore: release`, `Version Packages` | The same, by title |
| `CI_SHARD_PATTERN` | `test (2, 4)`, `test 2 of 4`, `test 2/4` | How a job's name says it is one shard. A regular expression with the named groups `family`, `shard` and `shards` |
| `CI_KEEP_STEPS_DAYS` | 120 | Days to keep steps, by far the largest table |
| `CI_LOG_DAYS` | 30 | How many days back to read jobs' logs for their tests. `0` reads none |
| `CI_MAX_CALLS` | 400 | Calls to GitHub one pass over one repository may make |
| `CI_RATE_FLOOR` | 1500 | Calls to leave the token's other users each hour |
| `GITHUB_API_URL` | github.com's | For GitHub Enterprise Server, `https://HOST/api/v3` |

**Check the shard names first.** Without the right pattern each shard is a job of its own, and "a typical run" shows ten
bars where it should show one. Compare the pattern with the job names from
`gh run view <id> --json jobs --jq '.jobs[].name'`.

## Tests from the logs

Every test tool ends by naming the tests that failed and how many ran, and GitHub keeps the log. The collector reads
that, so no workflow has to change and no test tool needs a plugin. It reads the log of each failed job, and of each job
one passed run a day for how many tests ran: on the default branch, else in the merge queue, else on a pull request.

| Stack | Read |
| --- | --- |
| Python | pytest, unittest |
| JavaScript and TypeScript | Vitest, Jest, Playwright, Mocha, Cypress, `node --test`, Bun, Deno |
| Go | `go test`, gotestsum |
| Rust | `cargo test`, cargo-nextest |
| Java and Kotlin | Maven Surefire, Gradle |
| .NET | `dotnet test` |
| Ruby | RSpec, Minitest, test-unit; also when parallel_tests or test-queue splits them |
| PHP | PHPUnit, Pest |
| Elixir | ExUnit |
| Swift | `swift test`: XCTest, Swift Testing |
| Shell, and anything that prints [TAP](https://testanything.org/tap-version-14-specification.html) | Bats and others |
| Policy | `terraform test`, `tofu test`, `opa test`, [`conftest verify`](https://www.conftest.dev/) |

Several tools in one job add up, and a job's shards count together. Tests that run while `docker build` makes an image,
or in a container of `docker compose up`, count too. Two tools say how many tests ran only when asked:

- **Go:** for a package that passes,
  [`go test ./...` prints one line and no count](https://pkg.go.dev/cmd/go#hdr-Test_packages). `go test -v` or gotestsum
  names each test.
- **Gradle** logs
  [only the tests that failed](https://docs.gradle.org/current/userguide/java_testing.html). With
  `testLogging { events("passed", "skipped", "failed") }` in the build file it names each one.

Suggest that change, and don't make it unasked: it makes the logs longer.

A test script of the team's own, such as a smoke test in shell, is read when it prints TAP:

```text
1..2
ok 1 - smoke.sh::health
not ok 2 - smoke.sh::login
# expected 200, got 500
```

What stands before `::` goes under "File", and the line after a failure, when it starts with `#`, is its message.

A tool that is not in the table needs a reader of its own in `test_logs.py`: a function that takes the log's lines,
added to `READERS`. Write it from a real log, one that passed and one that failed. Until then a step that runs tests and
fails is listed as "Step:" and its name, when the name has a word such as "test", "e2e" or "smoke".

- **What is stored:** the names of failed tests with the first 300 characters of their message, and each job's counts.
  The log itself is not. A message can quote what a test printed, so whoever may read the pages reads that too. Set
  `CI_LOG_DAYS` to `0` if that is not wanted: the Tests row then stays empty.
- **Of a long log**, the last 2 MiB are read, and before them only the lines near one that may tell of a test.
- **A job whose logs name no total on three days** is taken to run no tests, and asked again a week later.

## The first copy

Each finished run needs at least one call to read its jobs, each failed job one more for its log, and each job one more
for each day. The token's hour sets the pace: 5,000 calls less `CI_RATE_FLOOR`.

The collector reads what is new in every repository first. Then it goes back in turns, one batch from each: the last
day of all of them, their last two days, four, and so on. So the last days are right early, in every repository, and
the trends fill in backwards together.

- Count the runs before promising a time: `gh api "repos/OWNER/NAME/actions/runs?created=>=2026-01-31" --jq .total_count`.
  An answer of exactly 2,500 means at least that many: count a shorter range and multiply.
- For a busy repository start with a nearer `CI_SINCE`. Setting it further back later is safe: the collector goes on
  from where it is.
- "Runs still to read", under Data quality, counts down to 0.

A repository added later is copied from `CI_SINCE` too, beside the others. They share the token's calls, so its first
copy slows what is left of theirs, and never holds up their new runs. The log names a repository that the token cannot
read, and the others go on.

## Another owner's repositories

[A token is limited to one user's or one organization's
resources](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens),
and the collector takes one token. For the private repositories of a second owner, keep the same Grafana and the same
pages, and add:

1. a second database in the same PostgreSQL ([The two database roles](#the-two-database-roles)),
2. a second collector that writes to it, with that owner's token,
3. a second data source in Grafana that reads it.

The pages have a data source menu beside the repository menu. `publish_dashboards.py --source` with the new data source
answers with the addresses that open there.

## Where it can run

Anywhere that keeps one container running with no open port. It keeps nothing on disk.

| Place | How |
| --- | --- |
| Musher | `references/grafana-on-musher.md` |
| Beside an existing Grafana | Kubernetes (a Deployment with one replica), a Compose file, any container host |
| The user's scheduler | `ci_collector.py --once`, every 5 to 15 minutes. It stops when nothing is left to read, so the first call can take hours |
| A laptop | `assets/docker/compose.yaml`: database, collector and Grafana, for a first look |

Run one collector for each database. A second one waits until the first stops, so replacing the container is safe.

Don't run it as a scheduled GitHub Actions workflow against a database that only a private network can reach, and don't
open a database to the internet for it.

## The image

1. Copy `ci_collector.py`, `test_logs.py`, `schema.sql` and both files `assets/docker/Dockerfile*` to
   `.github/ci-dashboard/`, and `assets/build-collector.yml` to `.github/workflows/`. Set its branch to the repository's
   default one.
2. After the merge the workflow builds `ghcr.io/OWNER/NAME/ci-collector:<commit>` with the workflow's own token, and
   writes the name in its summary. Deploy that name: a commit as the tag says which code holds the token.
3. [A new package on ghcr.io is private](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).
   Keep it private and give the host a login that can read packages, or make it public. It holds only this open-source
   script and no secret, but
   [a package made public cannot be made private again](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility),
   so let the user decide.

If the repository pins base images by digest or builds through its own workflow, follow that instead.

## The two database roles

Grafana lets anyone who can edit a page, or query a data source, send any SQL. So use two roles:

```sql
CREATE ROLE ci_writer LOGIN PASSWORD '...';
CREATE ROLE ci_reader LOGIN PASSWORD '...';
CREATE DATABASE ci OWNER ci_writer;
REVOKE ALL ON DATABASE ci FROM PUBLIC;
GRANT CONNECT ON DATABASE ci TO ci_reader;
```

Up to PostgreSQL 14 every role may also create tables in the schema `public`. There, connect to `ci` and run
`REVOKE CREATE ON SCHEMA public FROM PUBLIC;` and `GRANT CREATE ON SCHEMA public TO ci_writer;`.
[PostgreSQL 15 took that right away](https://www.postgresql.org/docs/release/15.0/).

The collector signs in as `ci_writer`, with `CI_READER_ROLE=ci_reader`. Grafana's data source signs in as `ci_reader`.
Have the user type both passwords; `openssl rand -hex 24` makes one that needs no escaping in a URL.

The tables and views all start with `ci_`, and the collector touches nothing else. It drops and makes its views again
when `schema.sql` changes, so a view of the team's own needs another name.

## What it does in one pass

First, for every repository, it lists the workflows, the runs of the last day and the pull requests updated since the
last pass. Then, for the last day of every repository, then their last 2 days, 4, 7, 14 and 30, and then the rest:

1. Reads the jobs and steps of each finished run that is new or changed, newest first.
2. Reads the logs of the jobs that failed, and one passed run's of each job for each finished day.
3. Once a day, lists the last 35 days again, because
   [a run can be re-run for 30 days](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs),
   and writes down GitHub's own count of runs for each day.
4. Goes back one more day, down to `CI_SINCE`.

A repository's part of a pass ends at its call limit, and the whole pass four minutes after its listings. The next
carries on, seconds later while something is left to read. A repository that fails is named in the log and holds up no
other. Every write can be repeated.
