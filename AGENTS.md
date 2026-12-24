# sdk-agent-skills: notes for agents and maintainers

@README.md

This repository publishes several plugins, each in `plugins/<name>/` and each carrying one Agent Skill in
`plugins/<name>/skills/<name>/`. Other agents read every word of a skill literally, so an error here becomes their
error, made confidently.

## Rules for every plugin

- **Every fact needs a source you checked, opened when you wrote it.** Don't copy anything from memory or from another
  vendor's skill. Each plugin's own sources are under its rules below.
- **Link only to public URLs.** The private platform repositories are background only, and no skill names them.
- **Keep each SKILL.md short.** It stays under 500 lines, with the rules that always apply in the first screen. Detail
  goes in `references/`, one level deep, and SKILL.md names every file in its `references/`, `scripts/` and
  `assets/`.
- **One skill per plugin.** A user installs a plugin, or a skill by name, to get one job done. Split a skill only when
  trigger evals show that one description can't cover the work, and give a new job its own plugin.
- **A new plugin is a directory, then four lists.** Add `plugins/<name>/` with both manifests, a README and evals, then
  list it in both marketplaces, in `skills.sh.json` and in release-please's `extra-files` (both manifests and the
  SKILL.md). `scripts/check_skill.py` fails until all four agree with `plugins/`. Leave out `icon` and `logo` unless
  the plugin has an image it may use: both are optional, and the Musher logo is a trademark.
- **Never bump the version by hand.** Every plugin and skill carries the repository's one version. release-please's
  release pull request raises `version.txt`, every `plugin.json`, every skill's `metadata.version` and `CHANGELOG.md`
  together, and merging it tags `vX.Y.Z` and publishes the release. Claude Code only updates an installed plugin when
  its version changes, so a skill change reaches Claude Code users when the release pull request merges. Only a `feat`
  or `fix` commit cuts a release; a `docs` commit doesn't, so type a change to what a skill tells agents as one of
  those. The release workflow mints its token from the musher-release App, which needs the `RELEASE_APP_CLIENT_ID`
  variable and the `RELEASE_APP_PRIVATE_KEY` secret on this repository.
- **The Verify Plugin Evals workflow is advisory** until 2027-01-05, 30 days after it was added; then make it
  required. It runs every plugin's `evals/`.

## Rules for the musher plugin only

- **Its sources** for commands, flags, endpoints, field names, prices, limits and Console paths:
  - the live OpenAPI document, https://api.musher.dev/openapi.json;
  - the CLI's source on the branch its release carries (`musher-dev/musher-cli`);
  - the specifications (https://specifications.musher.dev);
  - the public docs (https://docs.musher.dev);
  - for `references/mcp.md`, the MCP server's own `tools/list` and what a call returned. Don't pin the page to a
    release; state the behaviour, and write "in one run" for anything you saw once.
- **No prices in the text.** A rate changes in the platform's pricing contract, never here, so the skill tells the
  agent to read the live figure and its `rateStatus`. `scripts/check_skill.py` fails on a dollar amount.
- **Refresh the Catalog index** with `task catalog`. Don't edit it by hand.
- **Name MCP tools as the server does.** It publishes outcome tools, each called with an `action` (an API operation
  id) and its `params`. Write a call as `tool(action=name)`, never the action bare. The MCP contract snapshot in
  `contracts/vendor/platform-api/` is the reference; replace it with `task deps:sync -- platform-api@X.Y.Z` when
  platform-api releases a change to its tools, never by hand.
- **Write only the eval mocks' responses.** A case's `mocks/musher/fixtures/<action>.json` is what the action
  answers. `task mocks` writes everything else in `mocks/musher/` (the tool files, `describe_action`, `_tools.json`)
  from the snapshot.

## Rules for the ci-timing plugin only

- **Every GitHub fact cites a public primary source you opened and checked when you wrote it**, linked where the
  skill states it: docs.github.com, the github.blog changelog, the `actions/upload-artifact` repository and its
  releases, docs.zizmor.sh, and opentelemetry.io for the record's attribute names. A behaviour GitHub doesn't
  document, seen only in API answers, is marked **observed** in `references/traps.md`, never stated as GitHub's
  promise. Don't cite a blog post, a forum answer or another tool's docs for GitHub's behaviour.
- **No private repository names, private URLs or internal numbers.** The skill is for anyone's repository. Examples use
  generic names, and the only Musher links are public pages.
- **The scripts stay generic and dependency-light.** `ci_timing.py` and `sticky_comment.py` import only the standard
  library; `check_step_names.py` needs only PyYAML, declared in its header. No repository, workflow or job name of
  ours is a default.
- **The default dictionary is the public one.** `scripts/step-verbs.json` is converted from the step verb dictionary
  in [musher-dev/engineering-conventions](https://github.com/musher-dev/engineering-conventions)
  (`definitions/github-actions/step-verbs.yml`), as `{phases, verbs, rejected}`. Change it there first, then here.
- **Long-term dashboards are the `ci-dashboard` skill's job.** This one may suggest it once; it never deploys anything or
  sends a report anywhere.

## Rules for the ci-dashboard plugin only

- **Every fact cites a public primary source you opened and checked when you wrote it**: docs.github.com,
  grafana.com/docs, postgresql.org, docs.musher.dev, and a test tool's own documentation for what it prints. A number
  the collector measured says so, and when.
- **No private repository names, private URLs or internal numbers**, in the pages' queries and titles too. Examples use
  generic names.
- **The collector only reads from GitHub**, needs nothing but `psycopg`, and never logs the token or the database's
  password. The publisher uses the standard library only.
- **A definition lives in one place:** what one run says in `ci_collector.py`, what needs several runs in a view of
  `schema.sql`. A panel's query never defines "failed", "gate" or "shard" again.
- **A test tool's reader in `test_logs.py` is written from a real log**, and has a sample of one in
  `scripts/fixtures/test_logs/`: made with a small project of our own, never copied from someone's repository.
- **The two pages keep `pluginVersion` on every panel.** Without it Grafana 12 migrates the scatter charts as if they
  were from before 11.1, and they show only "Err".
- **One pair of pages for every repository.** The skill looks for a Grafana and its CI pages first, and a new repository
  joins them. `publish_dashboards.py` never changes a page that is there unless it is told to with `--replace`.
- **Grafana on Musher is a suggestion**, only to a user who has no Grafana, with the live price read when it is made.
  Never write a price into the skill.
- **`task test:ci-dashboard` runs the publisher's tests** against a made-up Grafana, the log reader's on its samples,
  **and the collector's** against a PostgreSQL that it starts and removes.

## Known gaps the musher skill states, and removes once they're fixed

When the platform has a gap the skill must state, add a row here with where the skill says it and what removes it:

| Gap | Where the skill says it | Remove when |
| --- | --- | --- |
| Idle stop, invited viewers and viewer links aren't on for any organization, so their actions are missing from `tools/list` | SKILL.md (rule 7), `references/codebase.md` ("What isn't available yet"), `references/mcp.md` ("Call a tool with an action"), `references/operate.md` ("Idle stop"), `references/troubleshoot.md` ("Sharing") | They are on in production and the docs list their actions |

## Checks

`task check` runs what CI runs:

- `scripts/check_skill.py`, for every plugin and skill: size, links, that every bundled file is named, that the
  marketplaces, `skills.sh.json` and release-please's `extra-files` list exactly the plugins in `plugins/`, and that
  `version.txt`, every `plugin.json` and every skill's `metadata.version` carry one version. For the musher plugin
  only, that no dollar amount is stated;
- `scripts/check_mcp_tools.py` (musher only): that every MCP tool and `tool(action=name)` the skill names, and every tool and
  action the evals mock or grade, is one the server publishes, and that SKILL.md and `references/mcp.md` quote the
  server's summary sentence verbatim. It reads https://docs.musher.dev/agents/tools.json, and always checks the
  snapshot of platform-api's MCP contract in `contracts/vendor/platform-api/` too, so a run without the docs site
  gives the same answer;
- `scripts/gen_eval_mocks.py --check` (musher only): that the evals' MCP mocks are the ones the snapshot generates;
- the Agent Skills reference validator, on every skill (`task skills:validate`);
- the skills CLI's own discovery, which must list every skill (`task skills:discover`);
- actionlint and zizmor;
- the pinned conventions release.

`claude plugin validate . --strict` checks the marketplace and every plugin it lists. Run it locally before a release.
