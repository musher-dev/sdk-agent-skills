# Musher agent skills

Agent Skills and plugins for coding agents (Claude Code, Codex, Cursor, OpenClaw, Hermes Agent and others), from
[Musher](https://musher.dev).

Dependencies: [![engineering-conventions](https://github.com/musher-dev/sdk-agent-skills/raw/badges/engineering-conventions.svg)](https://github.com/musher-dev/sdk-agent-skills/tree/badges)
[![platform-api contracts](https://github.com/musher-dev/sdk-agent-skills/raw/badges/platform-api-contracts.svg)](https://github.com/musher-dev/sdk-agent-skills/tree/badges)

Each plugin carries one skill, and you can install them all or only the one you need:

| Plugin | Skill | What it teaches the agent |
| --- | --- | --- |
| [`musher`](plugins/musher/README.md) | `musher` | Deploy and operate apps, containers and self-hosted AI tools on Musher, through its MCP tools, API or CLI |
| [`ci-timing`](plugins/ci-timing/README.md) | `ci-timing` | Add a report to every pull request of a GitHub Actions repository: where its CI time went, by job, phase and critical path |
| [`ci-dashboard`](plugins/ci-dashboard/README.md) | `ci-dashboard` | Build the team's own Grafana CI dashboard: how long pull requests wait, what CI costs, what is slow and what breaks, over months |

## Install

Any agent that supports [Agent Skills](https://agentskills.io), through the
[skills CLI](https://github.com/vercel-labs/skills). Every skill:

```bash
npx skills add musher-dev/sdk-agent-skills
```

One skill, by its name in the table above:

```bash
npx skills add musher-dev/sdk-agent-skills --skill musher
npx skills add musher-dev/sdk-agent-skills --skill ci-timing
npx skills add musher-dev/sdk-agent-skills --skill ci-dashboard -g
```

`-g` installs for your user: the skill then works in every repository, and adds no files to the one you are in.
`ci-dashboard` belongs there, because one dashboard covers all your repositories. For the other two, choose: without
`-g`, the CLI can install into the current project, for you to commit and share with your team.

Add `-a <agent>` (such as `-a codex` or `-a cursor`) to choose the agent instead of letting the CLI detect it.

Claude Code 2.1.275 or later installs each plugin from this repository's marketplace by its name; run the command
once for each plugin you want:

```text
/plugin install musher --marketplace musher-dev/sdk-agent-skills
/plugin install ci-timing --marketplace musher-dev/sdk-agent-skills
/plugin install ci-dashboard --marketplace musher-dev/sdk-agent-skills
```

On an older Claude Code, add the marketplace first, then install each plugin from it:

```text
/plugin marketplace add musher-dev/sdk-agent-skills
/plugin install musher@musher
/plugin install ci-timing@musher
/plugin install ci-dashboard@musher
```

Cursor lists the same plugins, from `.cursor-plugin/marketplace.json`.

Claude Code doesn't update a plugin from a third-party marketplace on its own. Run `claude plugin update
<plugin>@musher`, choose **Update now** on the plugin in `/plugin`, or turn on auto-update for the `musher`
marketplace in `/plugin`.

## The musher plugin

With the `musher` skill installed, you can ask your agent to "host n8n for my team", "put Open WebUI with Ollama
online" or "deploy this container on Musher". The agent then:

- finds the right app in the Musher Catalog and tells you what it will cost per hour before deploying;
- deploys it through Musher's MCP tools when they're connected, or else through the Musher API or the `musher` CLI;
- waits until the app is healthy, then hands you its HTTPS URL;
- reads logs and status when something goes wrong.

The plugin also adds Musher's MCP server (`https://mcp.musher.dev/v1`). It carries no key: run `/mcp` in Claude Code,
choose the plugin's `musher` server and sign in through your browser. Claude Code names a plugin's tools with the
plugin and server names in front, such as `mcp__plugin_musher_musher__read_deployments`.

Every other agent, including Codex, Cursor, VS Code with Copilot, Gemini CLI, OpenCode, Devin, Pi, OpenClaw and
Hermes Agent, has its own install and sign-in steps at
[docs.musher.dev/agents/skill](https://docs.musher.dev/agents/skill).

### Try it

Start with a check that costs nothing but proves your agent can reach your organization:

> Check that you can reach my Musher organization: list my deployments, and tell me what n8n would cost per hour.
> Don't deploy anything.

Then deploy something:

> Host Open WebUI with Ollama on Musher for my team and give me the URL once it's healthy.

The agent looks the app up in the Catalog, tells you its hourly cost and waits for your yes. It then deploys the app,
waits until the deployment is `ACTIVE` and `READY`, and gives you its HTTPS URL. A new organization starts with a
balance of $0, so add funds first (below).

### What you need

- **A Musher account.** Sign up at [musher.dev](https://musher.dev).
- **Musher's MCP server, or an API key.** With the server (`https://mcp.musher.dev/v1`) connected, the agent signs in
  through your browser and needs no key; [docs.musher.dev/agents](https://docs.musher.dev/agents) has the steps for
  each agent. The API and the CLI routes need an API key, set as `MUSHER_API_KEY` in the agent's environment.
  An Owner or Admin creates one at [console.musher.dev](https://console.musher.dev), under **Settings → MCP
  and API keys → Create API key**, for **A script, app or CI**. Don't paste it into the chat; the skill tells the agent
  never to ask for it.
- **A balance.** Usage is prepaid. An Owner or Admin adds funds in the Console under **Settings → Billing →
  Add funds**. Compute is billed only from the moment a deployment is healthy, and a deploy that fails first is never
  billed.
- **For building and deploying your own code with the CLI:** the `musher` CLI 0.5.0 or later
  ([install it](https://docs.musher.dev/get-started/install-the-cli)), Docker or BuildKit, and a container registry
  to push to. An image that is already pushed also deploys through the MCP tools or the API.

### What the skill covers

| Task | How the agent does it |
| --- | --- |
| Deploy a Catalog app (n8n, Open WebUI, LiteLLM, Langfuse, OpenClaw, Hermes Agent, Flowise, Qdrant, …) | The MCP tools, or the API |
| Deploy your own container image | The MCP tools, `musher deploy --image`, or the API |
| Build and deploy a repository | `musher deploy` |
| Write and validate a blueprint for a multi-service app | The published v2 schemas, and the MCP tools' or the API's validation |
| Status, URLs, logs, restart, roll back, suspend | The MCP tools, the API or the CLI |
| Explain a failed deploy, a `402`, or another error | The skill's troubleshooting reference |

When the MCP tools are connected the agent uses them first and needs no key. It stays non-interactive, sends
idempotency keys with every write, and asks you before anything that bills.

## The ci-timing plugin

With the `ci-timing` skill installed, ask your agent to "show where our pull requests' CI time goes" in a repository
whose CI runs on GitHub Actions. The agent:

- names every workflow step with a verb that says its phase (setup, download, build, check, test, publish, report or
  teardown), and asks you before adding a verb of its own;
- adds a check that fails on an unnamed step or a name without such a verb;
- adds one job after the others that posts a comment on each pull request (wall time, job time, queue, the whole pull
  request's total, time by phase and the critical path) and links to one static page with every job's waterfall;
- reads the first report and suggests the changes that would save the most time.

The job reads only GitHub's API, with the workflow's own token; nothing is sent to Musher. It needs no Musher account.
See [its README](plugins/ci-timing/README.md).

## The ci-dashboard plugin

With the `ci-dashboard` skill installed, ask your agent to "build a CI dashboard for our repository". You get two Grafana
pages about your own GitHub Actions: how long a pull request waits, what CI costs in machine time, which jobs and steps
are slow, what fails, and whether any of it is getting better. The agent:

- reads your workflows, and asks whether you already have Grafana. If not, it suggests running one on Musher, shows the
  price first, and offers a free version on your laptop;
- adds a small collector to your repository, in a pull request. It copies your CI history from GitHub into your own
  PostgreSQL database, with a token that can only read;
- publishes the two pages, and compares their numbers with GitHub before it says they work.

Your data stays in your database. It needs no Musher account unless you choose to run Grafana there. See
[its README](plugins/ci-dashboard/README.md).

## Repository layout

| Path | Holds |
| --- | --- |
| `plugins/<plugin>/` | One plugin. Its name is its directory's |
| `plugins/<plugin>/skills/<skill>/` | The plugin's skill: `SKILL.md`, and the `references/`, `scripts/` and `assets/` it names |
| `plugins/<plugin>/.claude-plugin/plugin.json` | The Claude Code plugin |
| `plugins/<plugin>/.cursor-plugin/plugin.json` | The same plugin, for Cursor |
| `plugins/<plugin>/evals/` | Trigger and behaviour evals for `claude plugin eval` |
| `plugins/<plugin>/README.md` | The plugin's own README: what it contains, and what it sends and where |
| `plugins/musher/.mcp.json` | Musher's MCP server, which the `musher` plugin adds |
| `plugins/musher/evals/**/mocks/` | The `musher` evals' MCP mocks, generated from the contract snapshot |
| `plugins/ci-timing/skills/ci-timing/scripts/`, `assets/` | The files the `ci-timing` skill copies into a repository: the collector, the comment poster, the step-name check, the verb dictionary and an example job |
| `plugins/ci-dashboard/skills/ci-dashboard/scripts/`, `assets/` | The `ci-dashboard` skill's collector, its tables, the page publisher, the two Grafana pages, and the files that run them |
| `.claude-plugin/marketplace.json` | The marketplace that lists every plugin |
| `.cursor-plugin/marketplace.json` | The same marketplace, for Cursor and cursor.directory |
| `skills.sh.json` | Where the skills CLI finds each plugin's skills |
| `.github/release-please/`, `version.txt` | The release configuration and the current version, which every plugin and skill carries |
| `scripts/` | Repository tooling: the Catalog index generator, the skill checks and the `ci-dashboard` collector's tests. Not shipped to agents |
| `contracts/vendor/platform-api/` | A snapshot of platform-api's MCP contract (`release.json` names the release), which the `musher` checks and eval mocks read. Not shipped to agents |

A `SKILL.md` stays short, with the rules that always apply in its first screen. Detail lives in `references/`, which an
agent reads only when the task needs it.

## Developing

```bash
task setup    # install the pinned tools
task check    # every gate CI runs
task catalog  # refresh the musher skill's Catalog index from the live Catalog
```

See [AGENTS.md](AGENTS.md) for how to keep the skills accurate.

Releases are cut by release-please. Merging a change to `main` updates its release pull request. Merging that pull
request raises the one version in `version.txt`, every `plugin.json` and every `SKILL.md`, writes `CHANGELOG.md`, and
tags and publishes `vX.Y.Z`.

## License

[MIT](LICENSE), for this repository's code and text. The Musher name and logo, including the plugin icon
(`plugins/musher/.claude-plugin/icon.png`), are Musher's own marks and aren't licensed under it.
