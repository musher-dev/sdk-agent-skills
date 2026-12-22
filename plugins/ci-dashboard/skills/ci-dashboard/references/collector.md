# The collector

`scripts/ci_collector.py` copies workflow runs, jobs, steps and pull requests from GitHub's API into PostgreSQL. It only
reads from GitHub, writes to one database, and sends nothing anywhere else.

A copy is worth having because GitHub does not keep history for good:
[workflow runs, logs and artifacts are kept 90 days by default](https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization).
The collector keeps runs and jobs for good, and steps for `CI_KEEP_STEPS_DAYS`.

## Contents

- [The token](#the-token)
- [Settings](#settings)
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
| `CI_MAX_CALLS` | 400 | Calls to GitHub one pass over one repository may make |
| `CI_RATE_FLOOR` | 1500 | Calls to leave the token's other users each hour |
| `GITHUB_API_URL` | github.com's | For GitHub Enterprise Server, `https://HOST/api/v3` |

**Check the shard names first.** Without the right pattern each shard is a job of its own, and "a typical run" shows ten
bars where it should show one. Compare the pattern with the job names from
`gh run view <id> --json jobs --jq '.jobs[].name'`.

## The first copy

Each finished run needs at least one call to read its jobs, and GitHub took 0.4 to 2 seconds to answer it when this was
written. The collector copied about 1,000 to 2,000 runs an hour then, all repositories together, newest runs first: the
last days are right early, and the trends fill in backwards.

- Count the runs before promising a time: `gh api "repos/OWNER/NAME/actions/runs?created=>=2026-01-31" --jq .total_count`.
  An answer of exactly 2,500 means at least that many: count a shorter range and multiply.
- For a busy repository start with a nearer `CI_SINCE`. Setting it further back later is safe: the collector goes on
  from where it is.
- "Runs still to read", under Data quality, counts down to 0.

A repository added later is copied from `CI_SINCE` too, beside the others. They share the token's calls, so its first
copy slows theirs down a little. The log names a repository that the token cannot read, and the others go on.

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

1. Copy `ci_collector.py`, `schema.sql` and both files `assets/docker/Dockerfile*` to `.github/ci-dashboard/`, and
   `assets/build-collector.yml` to `.github/workflows/`. Set its branch to the repository's default one.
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

1. Lists the workflows, the runs of the last day and the pull requests updated since the last pass.
2. Reads the jobs and steps of each finished run that is new or changed, newest first.
3. Once a day, lists the last 35 days again, because
   [a run can be re-run for 30 days](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs),
   and writes down GitHub's own count of runs for each day.
4. With nothing else to do, goes back one more day, down to `CI_SINCE`.

Each pass stops at its call limit or after four minutes, and the next carries on. Every write can be repeated.
