# CI timing plugin

The `ci-timing` plugin teaches a coding agent to add a per-pull-request CI timing report to a GitHub Actions
repository. Ask it to "show where our pull requests' CI time goes" or "add a CI timing report to our PRs". It names
every workflow step with a verb that says which phase of the job the step is (setup, download, build, check, test,
publish, report or teardown), adds a check that keeps steps named, and adds one job that runs after the others. That
job posts a comment on each pull request with the wall time, job time, queue, the whole pull request's total, time by
phase and the critical path, linking to one static page with a waterfall of every job. The agent then reads the first
report and suggests where time can be saved.

## Install

In Claude Code 2.1.275 or later:

```text
/plugin install ci-timing --marketplace musher-dev/sdk-agent-skills
```

On an older Claude Code, run `/plugin marketplace add musher-dev/sdk-agent-skills`, then
`/plugin install ci-timing@musher`. Other agents install the skill alone with the
[skills CLI](https://github.com/vercel-labs/skills):

```bash
npx skills add musher-dev/sdk-agent-skills --skill ci-timing
```

It doesn't need the `musher` plugin or a Musher account.

## What it contains

- `skills/ci-timing/`: the `ci-timing` Agent Skill: `SKILL.md`, its `references/`, and files the agent copies into
  your repository:
  - `scripts/ci_timing.py`, the collector, and `scripts/sticky_comment.py`, which posts its comment. Python 3.11 or
    later, standard library only.
  - `scripts/check_step_names.py`, the step-name check. Python 3.11 or later and PyYAML.
  - `scripts/step-verbs.json`, the default verb dictionary.
  - `assets/ci-timing-job.yml`, an example of the jobs to add.
- `evals/`: trigger evals for `claude plugin eval`.
- `.claude-plugin/plugin.json` and `.cursor-plugin/plugin.json`: the manifests for Claude Code and Cursor.

The plugin has no hooks, no commands, no MCP server and no telemetry. In your agent's session, the skill is
instructions; the agent edits your repository's workflows only as you ask, in a pull request.

## What it sends, and where

- **From your workflow, only to GitHub's REST API, with the workflow's own `GITHUB_TOKEN`.** The collector job reads
  the head commit's workflow runs and their jobs, the pull request, and the earlier runs of its branch (`actions:
  read`). It posts or updates one comment on the pull request (`pull-requests: write`). It uploads the page and a JSON
  record as artifacts of the run, which stay in your repository and expire with its artifact retention.
- **Nothing else.** The scripts make no other network call, need no secret, and send nothing to Musher or anyone
  else. The page loads no script, font or file from anywhere.
- **The agent** reads your repository's workflows and, to read a report, your runs through whatever GitHub access you
  have given it.

The skill may mention that a team wanting long-term CI dashboards can host Grafana on Musher. That is a suggestion
only; nothing in the plugin deploys anything or sends reports anywhere.

Source, issues and releases: [musher-dev/sdk-agent-skills](https://github.com/musher-dev/sdk-agent-skills).

## License

MIT, for the plugin's code and text. Copy and adapt the scripts in your own repository under its terms.
