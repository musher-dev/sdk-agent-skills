---
name: musher
description: >-
  Deploys and operates apps, containers and self-hosted AI tools on Musher
  (musher.dev): installs Catalog tools such as n8n, Open WebUI, LiteLLM,
  Langfuse, OpenClaw, Hermes Agent and Ollama, runs databases such as Postgres
  and Qdrant, deploys a container image or a Dockerfile, writes a small
  internal tool to a codebase and hosts it behind sign-in where the
  organization has codebases, writes and validates blueprints, and checks
  status, logs, cost and failed deploys, through the musher CLI, the Musher
  HTTP API or Musher's MCP tools.
  Use when the user mentions Musher, musher.dev, the musher CLI or a Musher
  blueprint, or wants an always-on host for one of these tools, for their own
  container, or for a tool their agent builds on Musher. Not for running these
  tools or writing code locally, or for using them, such as writing n8n
  workflows.
license: MIT
compatibility: >-
  Works through Musher's MCP tools when the session has the server
  (https://mcp.musher.dev/v1) connected, with no key. The API and CLI routes need
  network access to api.musher.dev and a Musher API key in MUSHER_API_KEY.
  Building and deploying the user's own code with the CLI needs musher CLI
  0.5.0 or later, Docker or BuildKit, and a container registry to push to.
metadata:
  author: musher-dev
  version: "0.4.14" # x-release-please-version
  homepage: https://docs.musher.dev/
---

# Musher

Musher runs containers and open-source apps as **deployments** with HTTPS URLs, persistent volumes and logs. You can
reach it three ways: the `musher` CLI, the HTTP API at `https://api.musher.dev`, and the Console at
`https://console.musher.dev`, where a person signs in. A session that has Musher's MCP server connected reaches the
same operations as tools. The server describes itself as: "Deploy, fix and run apps on Musher: catalog apps,
blueprints, logs, secrets and AI gateways."

## Rules that always apply

1. **Never ask the user to paste a key into the chat, and never put a key on a command line.** Musher's MCP tools
   need no key. The API and the CLI read one from `MUSHER_API_KEY`. With neither the tools nor the key, tell the user
   how to get one of them (the preflight, below) and stop.
2. **Confirm before anything that bills.** Before a deploy, get the cost: a Catalog app's estimate
   (`references/catalog.md`), or each node's compute profile pricing for the user's own app
   (`references/auth-and-billing.md`). Tell the user the hourly figure and the compute profile, and wait for a yes. Every rate is a launch rate that may change, so
   quote the live figure, never one from memory.
3. **Never report success before you see it.** A deploy is done when the deployment's `status.phase` is `ACTIVE`,
   its `status.readiness` is `READY`, and you have its URL. `PROVISIONING` is not done, and after an update the
   phase stays `ACTIVE` while the app is down. A `status.phase` of `FAILED`, or a `status.health` of `DEGRADED` or
   `UNHEALTHY`, means read the logs (`references/troubleshoot.md`).
4. **Stay non-interactive.** Pass `--json --no-input` to the CLI. Send an `Idempotency-Key` header (a fresh UUID per
   intended action) with every API write, so a retry cannot create a second deployment.
5. **You cannot pay, create keys, or add members to the organization.** Those need a person in the Console. Say
   exactly what to click, then wait.
6. **Never put application source in a component's `spec.workload.files` or in a `command:` heredoc.** They are for
   configuration. Source you write goes in a codebase (`references/codebase.md`), or in an image the user builds.
7. **Say plainly when a feature isn't on.** Musher doesn't offer idle stop or outside viewers (invited viewers and
   viewer links) yet, and a tool or action that isn't on for an organization is simply not listed. Tell the person
   it isn't available to them yet, then offer what is; never imitate it with other tools.

## Pick the route

| The user wants | Route | Read |
| --- | --- | --- |
| Anything below, when the session has Musher's MCP tools (`find_apps`, `deploy_app`, `read_deployments`, …) | The tools | `references/mcp.md` |
| An app from the Catalog (n8n, Open WebUI, LiteLLM, OpenClaw, …) | API `deployments:cloneFromListing`; or, with the MCP tools, `deploy_app(action=clone_deployment_from_listing)` | `references/catalog.md`, `references/mcp.md` |
| A small tool or page you write yourself (a dashboard, a form, a small API), with the MCP tools | A codebase: `edit_codebase(action=create_codebase)` → `edit_codebase(action=write_codebase_files)` → `manage_codebases(action=deploy_codebase)` | `references/codebase.md`; `scripts/codebase_upload.py` uploads a local folder |
| Their own image (`ghcr.io/…:tag`) | CLI `musher deploy --image`; or, with the MCP tools, `edit_component(action=create_component)` → `edit_blueprint(action=create_blueprint)` → `deploy_app(action=deploy_blueprint)`; or the API with a blueprint | `references/deploy-own-app.md`, `references/mcp.md` |
| Their own repository or Dockerfile, built and deployed | CLI `musher init` + `musher deploy` | `references/deploy-own-app.md` |
| A multi-service app, or a change to a Catalog app | A blueprint | `references/blueprints.md` |
| Status, logs, restart, rollback, suspend | CLI or API; or the MCP tools | `references/operate.md` |
| A deploy that failed or a `4xx` error | Read the problem document | `references/troubleshoot.md` |
| Keys, organizations, balance, `402` | — | `references/auth-and-billing.md` |

**Check the CLI before you rely on it.** Run `musher deploy --help`. If the command is missing, the installed CLI is
an older bundle-era release (0.3.x) that cannot deploy. Deploying needs 0.4.1 or later (`musher version` prints it).
Tell the user how to upgrade (`references/deploy-own-app.md`) and ask before you run anything, or use the MCP tools
or the API instead.

## Preflight, in this order

0. **Tools.** If the session has Musher's MCP tools, use them and skip the key: follow `references/mcp.md`. A client
   may show a tool with a prefix, such as `mcp__musher__read_deployments`, so match the name's end. Each tool takes
   an `action`, one of the actions its description lists, and that action's arguments in `params`; this skill writes
   that as `tool(action=name)`. **Don't guess an action's parameters:** call `describe_action` with the action's name
   first. The tools act in the one organization the person chose when they connected, so step 2 is done; step 3
   still applies, through the tools' answers.
1. **Key**, for the API and the CLI. `MUSHER_API_KEY` is set. If it isn't, and there are no tools, offer the user
   both ways in, then stop until one is ready:
   - connect Musher's MCP server, which signs in through the browser and needs no key
     (`references/mcp.md`, "Connect the server");
   - or create an API key at https://console.musher.dev (**Settings → MCP and API keys → Create API key**, for
     **A script, app or CI**; it takes the Owner or Admin role) and set it as `MUSHER_API_KEY` in this environment.
     A key is bound to one organization and acts as the person who created it.
2. **Organization.** `GET /v1/organizations` lists the caller's organizations in `data`; take the
   `id` the deploy paths need.
3. **Balance.** Usage is prepaid. A new organization starts with no balance, and a deploy it cannot cover returns
   `402 payment-required`. Then tell the user that an Owner or Admin must add funds in the Console:
   **Settings** in the sidebar, then **Billing → Add funds** (by card; the dialog states the minimum). You cannot do
   it for them.

Send the key on standard input with `-H @-`, never as an argument: `printf` is a shell builtin, so the key never
reaches a process list. Standard input then carries the header, so give a body with `-d '…'`, not `-d @-`.

```bash
printf 'Authorization: Bearer %s\n' "$MUSHER_API_KEY" | curl -fsS -H @- https://api.musher.dev/v1/organizations
```

## Deploy a Catalog app (the common case)

1. **Find the listing.** If the user named an app, look it up by slug:
   `GET /v1/catalog/listings:bySlug?slug=n8n`. If the name is approximate, search:
   `GET /v1/catalog/listings:search?q=…`. Both are anonymous. Only a `BLUEPRINT` listing deploys on its own; a
   `COMPONENT` listing (Postgres, Redis, pgvector, …) is a part you add to a blueprint.
2. **Price it:** `GET /v1/catalog/listings/{id}/cost-estimate`. This is anonymous and covers compute only. Storage is
   billed separately for as long as a volume exists. Confirm the cost with the user (rule 2).
3. **Read its parameters:**
   `GET /v1/blueprints/{blueprintId}/versions/{blueprintVersion}/deploy-form`, with the ids from the listing.
   Generated credentials are filled in for you. Ask the user only for required fields that have no default.
4. **Deploy:**

```bash
printf 'Authorization: Bearer %s\n' "$MUSHER_API_KEY" | curl -fsS -X POST -H @- \
  "https://api.musher.dev/v1/organizations/$ORG_ID/deployments:cloneFromListing" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"listingId": "<listing id>", "name": "team-n8n"}'
```

   `name` is lowercase letters, digits and hyphens, starting with a letter. The response is the deployment, already
   in `PROVISIONING`. A `422` lists every problem in `errors`, and nothing is created.
5. **Wait for it:** poll `GET /v1/deployments/{id}` (the id is `metadata.id`) until `status.phase` is
   `ACTIVE` and `status.readiness` is `READY`. Then `GET /v1/organizations/{org}/deployments/{id}/endpoints` lists each endpoint. `publicUrl` holds the
   bare hostname: put `publicScheme` and `://` in front of it. Report the URL and the hourly cost.

## Deploy the user's own container

With an image that already exists, and musher CLI 0.4.1 or later:

```bash
musher deploy api --image ghcr.io/acme/api:v1.4.2 --port 8080 --json --no-input
```

Deploying the same name again updates that deployment in place, keeping its URL. Building from source, private
images and the blueprint route are in `references/deploy-own-app.md`.

## Billing facts to state plainly

- Compute is billed by the second at an hourly rate, starting when the deployment first reaches `ACTIVE` and stopping
  when it is suspended or deleted. A deploy that is refused, or that fails before it first runs, is never billed.
- Storage is billed while a volume exists, even when the deployment is suspended.
- The cost estimate covers compute only. Storage, egress and inference are billed separately.

## When something goes wrong

Every API error is an RFC 9457 problem document (`application/problem+json`) with `type`, `title`, `status`,
`detail` and `traceId`. Quote `detail` to the user. The CLI exits with a specific code, such as 2 for auth, 8 for a
failed deploy, 11 for an invalid spec and 12 for an entitlement problem. See `references/troubleshoot.md`.
