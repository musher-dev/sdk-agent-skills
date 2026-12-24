# CI dashboard plugin

The `ci-dashboard` plugin teaches a coding agent to build your team's own Grafana dashboard about its GitHub Actions. Ask
it to "build a CI dashboard for our repository" or "show our CI times and failures in Grafana". You get two pages:

- **CI pipeline:** is the default branch green, how long a pull request waits, what a push and a pull request cost in
  machine time, which jobs and steps are slow, which jobs and tests fail, how many tests run, and whether any of it is
  getting better.
- **CI job detail:** one job in depth: each run, its steps, its failures, its runners, and one whole run job by job.

A small collector copies your CI history from GitHub into a PostgreSQL database of yours every few minutes, and the
pages read it. The copy keeps history that GitHub deletes. If you have a Grafana, the agent uses it. If you don't, it
suggests running one on [Musher](https://musher.dev), shows you the price first, and offers a free version that runs on
your laptop.

It reads test results from the logs of the common test tools for Python, JavaScript, Go, Rust, Java, .NET, Ruby, PHP,
Elixir and more, so your workflows stay as they are.

One pair of pages shows all your repositories. Once you have them, ask it to "add this repository to our CI dashboard":
it finds the pages and adds the repository to their menu, and builds nothing twice.

## Install

In Claude Code 2.1.275 or later:

```text
/plugin install ci-dashboard --marketplace musher-dev/sdk-agent-skills
```

On an older Claude Code, run `/plugin marketplace add musher-dev/sdk-agent-skills`, then
`/plugin install ci-dashboard@musher`. Other agents install the skill alone with the
[skills CLI](https://github.com/vercel-labs/skills):

```bash
npx skills add musher-dev/sdk-agent-skills --skill ci-dashboard -g
```

`-g` installs the skill for your user, not into the folder you are in. You need it once: one dashboard covers all your
repositories, so ask for any of them by name, from any folder.

It doesn't need the `musher` or the `ci-timing` plugin. It needs a Musher account only if you choose to run Grafana
there.

## What you need

- Repositories whose CI runs on GitHub Actions.
- A GitHub token that can read Actions and pull requests on them, and nothing else. You make it, and type it where the
  collector runs, never in the chat.
- PostgreSQL 14 or later, Grafana 12.4 or later, and somewhere to run one container. Musher or your laptop gives you all
  three.

## What it contains

- `skills/ci-dashboard/`: the `ci-dashboard` Agent Skill: `SKILL.md`, its `references/`, and the files the agent uses:
  - `scripts/ci_collector.py`, `scripts/test_logs.py` and `scripts/schema.sql`, the collector, its reader of test
    results and its tables. Python 3.11 or later and psycopg 3.
  - `scripts/publish_dashboards.py`, which publishes the pages. Python 3.11 or later, standard library only.
  - `assets/ci-pipeline.json` and `assets/ci-job-detail.json`, the two pages.
  - `assets/docker/` and `assets/build-collector.yml`, which build the collector's image and run everything on a laptop.
  - `assets/musher/`, the collector as a part of Musher's Grafana app.
- `evals/`: trigger evals for `claude plugin eval`.
- `.claude-plugin/plugin.json` and `.cursor-plugin/plugin.json`: the manifests for Claude Code and Cursor.

The plugin has no hooks, no commands, no MCP server and no telemetry.

## What it sends, and where

- **The collector** reads from GitHub's REST API with your token: workflow runs, jobs, steps and pull requests. That
  includes their titles, branch names and the login of whoever started a run. From the logs of jobs it keeps the names
  of failed tests, the start of their messages and how many tests ran; you can turn that off. It writes them to your
  database, and sends nothing anywhere else.
- **The publisher** sends the two pages to your Grafana, with a token or password you set in your shell.
- **The build workflow** pushes the collector's image to your own repository's packages on GitHub, with the workflow's
  own token.
- **If you choose Musher,** your database and Grafana run in your Musher organization, like any other app there.
- **The agent** reads your repository's workflows, and your runs, through whatever GitHub access you have given it.

Nothing is sent to Musher or anyone else unless you choose to run Grafana there.

Source, issues and releases: [musher-dev/sdk-agent-skills](https://github.com/musher-dev/sdk-agent-skills).

## License

MIT, for the plugin's code and text. Copy and adapt the scripts in your own repository under its terms.
