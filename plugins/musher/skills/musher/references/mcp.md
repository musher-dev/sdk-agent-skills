# Working through Musher's MCP tools

Musher's MCP server, in its own words: "Deploy, fix and run apps on Musher: catalog apps, blueprints, logs, secrets
and AI gateways."

Use this page when the session has that server connected: tools named `find_apps`, `deploy_app`, `read_deployments`,
`diagnose_deployment` and so on. This route needs no API key. If the session has no such tools, tell the user how to
connect the server ([Connect the server](#connect-the-server)), or use the API or the CLI.

The server ships often. Where a tool's own description disagrees with this page, believe the tool.

**Tool names may carry a prefix.** This page names tools bare, as the server does. A client can show them with its own
prefix: Claude Code shows `mcp__musher__read_deployments` for a server added as `musher`, and
`mcp__plugin_musher_musher__read_deployments` for the one this skill's plugin adds. Match a tool by the end of its name.

## Contents

- [Connect the server](#connect-the-server)
- [What the server is](#what-the-server-is)
- [Call a tool with an action](#call-a-tool-with-an-action)
- [Tools](#tools)
- [Deploy a Catalog app, in order](#deploy-a-catalog-app-in-order)
- [Write and run a codebase](#write-and-run-a-codebase)
- [Deploy your own image, in order](#deploy-your-own-image-in-order)
- [Read a validation answer](#read-a-validation-answer)
- [Choose a compute profile that places](#choose-a-compute-profile-that-places)
- [Updates roll every node](#updates-roll-every-node)
- [Parameters and the deploy form](#parameters-and-the-deploy-form)
- [Sign-in on an endpoint](#sign-in-on-an-endpoint)
- [A language model without a key](#a-language-model-without-a-key)
- [Gotchas](#gotchas)

## Connect the server

Never connect it yourself: don't edit the client's configuration, and don't sign in for the person. When the session
has no Musher tools and no `MUSHER_API_KEY`, tell the user:

- The server is `https://mcp.musher.dev/v1`, a remote MCP server over Streamable HTTP.
  `https://mcp.musher.dev`, with no version, is the same server: a client connected there has nothing to change.
- Their client signs in with OAuth in the browser, and they choose the organization and the role it works under. No
  key goes in the client's configuration.
- The steps for each client are at https://docs.musher.dev/agents. In Claude Code it is
  `claude mcp add --transport http musher https://mcp.musher.dev/v1`, then `/mcp` to sign in. Installing this skill's
  Claude Code plugin adds the same server; the user still signs in with `/mcp`.
- Their organization's client access policy has to admit the client.

Then wait for them. If they would rather use an API key, take the API route in SKILL.md.

## What the server is

- Every tool acts as the person who connected it, in the one organization they chose. No action takes an
  organization id. A write runs the moment you call it. Rule 2 in SKILL.md still applies: confirm before anything
  that bills.
- An **MCP key is not an API key**, though both start with `mush_`. The MCP server answers an API key
  `401 invalid_token`, exactly as it answers a wrong key. The API answers an MCP key `401` with the detail "API key is
  not valid for this API surface". A person chooses the use, API or MCP, when they create the key in the Console.
- A refused call comes back as the tool's result with `isError: true`. The text says why, and for an action that is
  misspelled or on another tool it names the closest action and its tool. Read it before you retry. The whole problem
  document (`type`, `status`, `traceId`) is in the result's `_meta` under `dev.musher/problem`.
- Past the rate limit the server answers `429` with a `Retry-After` header. Wait that many seconds.

## Call a tool with an action

Each tool is named for an outcome and runs several **actions**. An action is one of the API's operations, named by
its operation id. Every call has the same shape:

```json
{
  "action": "get_deployment",
  "params": {"deployment_id": "6d2f8a4c-1e3b-4c5d-9f7a-2b4c6d8e0f1a"},
  "idempotencyKey": "only-on-a-write-0001"
}
```

- `action` is one of the actions the tool's description lists, under **Actions:**. Each line there names the action,
  its arguments (a `?` marks an optional one) and what it does.
- `params` holds that action's arguments: the ids and filters, and a `body` for a write.
- `idempotencyKey` goes beside `action` and `params`, never inside them, and only on a tool that writes.
- This page writes a call as `tool(action=name)`: `read_deployments(action=get_deployment)` is the
  `read_deployments` tool called with `"action": "get_deployment"`.
- **Don't guess an action's parameters.** Before the first call of an action, or after a call is refused for its
  parameters, call `describe_action` with that action's name. It returns the action's whole parameter schema and
  changes nothing. A refused call carries the schema too.
- A call to an action that is not on the tool's list is refused. A person sees only the actions their own role and
  the role they chose for the client both allow, so an action missing from a tool's list may be one their role
  withholds: say so, rather than working around it.
- A feature that isn't on for an organization has its actions left out too, and a tool left with no action is not
  listed at all. Idle stop, invited viewers and viewer links aren't on for any organization yet. When one is
  missing, tell the person plainly that it isn't available to them yet, and don't imitate it with other tools
  (`codebase.md`, "When the tools are missing").

## Tools

The server has these tools; one whose feature isn't on for the organization isn't listed. `find_apps`, `deploy_app`,
`read_deployments`, `diagnose_deployment` and `describe_action` are where a task starts; a client with tool search
finds the others by what they do.

| Tool | What it is for |
| --- | --- |
| `find_apps` | The Catalog: search and read listings, their cost estimate and deploy form, and whether a deploy can place |
| `deploy_app` | Deploy a Catalog app or one of the organization's blueprints |
| `read_deployments` | Deployed apps: status, endpoints, releases, activity, environments, volumes |
| `diagnose_deployment` | Why an app fails: logs, build logs, metrics, replicas, page previews |
| `describe_action` | One action's whole parameter schema |
| `manage_deployment` | Update, restart, redeploy, retry, roll back, suspend, resume, cancel or delete an app |
| `configure_deployment` | Environments, page previews, custom domains (recorded only), and asking a person to fill an app's settings |
| `read_components` | The organization's components, and validating a component document |
| `edit_component` | Create a component or a new draft revision |
| `publish_component` | Publish, deprecate, withdraw or delete a component revision |
| `read_codebases` | The organization's codebases: their files, searches and snapshots |
| `edit_codebase` | Create a codebase, write, edit, move or upload its files, take a snapshot |
| `manage_codebases` | Run a codebase as an app with no build, restore a snapshot, remove files, delete a codebase |
| `read_blueprints` | The organization's blueprints, their documents, and validating a blueprint document |
| `edit_blueprint` | Create a blueprint, copy one from a Catalog listing, or change a draft revision |
| `publish_blueprint` | Publish, withdraw or delete a blueprint revision |
| `read_settings` | Variables, connections, LLM connections and registry credentials |
| `change_settings` | Add or update those settings |
| `remove_settings` | Delete or rotate those settings |
| `read_infrastructure` | Compute profiles and their prices, accelerators, the organization's cloud accounts |
| `manage_infrastructure` | Connect or change the organization's cloud accounts |
| `lookup_reference` | Regions and other places, connectors, and the published schemas |
| `read_account` | The organization, its permissions, spend and usage, and the plans Musher offers |
| `manage_usage_alerts` | Usage alerts |
| `read_models` | AI models, providers, inference gateways and routers |
| `add_models` | Add models, provider accounts, gateways and routers |
| `manage_models` | Change or remove those |
| `read_agents` | The organization's agents: what each does, who answers for it, and which one you are |
| `edit_agent` | Change an agent's title |
| `read_desks` | The organization's desks, each a place for one area of ongoing work |
| `edit_desk` | Open a desk, or change its details or charter |
| `submit_feedback` | Tell Musher what it made hard, when the person asks you to or agrees |

`submit_feedback` takes the same `{action, params}` shape as every other tool, with `submit_feedback` as its one
action. Use it only for what Musher itself made hard, never for an error in the person's own app. Send it only when the
person asks you to, or agrees when you offer after Musher made their task hard.

The public list of every tool and its actions is at https://docs.musher.dev/agents/tools.

## Deploy a Catalog app, in order

1. Find the listing. When the user names the app, `find_apps(action=get_catalog_listing_by_slug)` with its `slug`
   (`n8n`); when the name is approximate, `find_apps(action=search_catalog_listings)` with `q`. Only a `BLUEPRINT`
   listing deploys on its own. Keep its `id`, `blueprintId` and `blueprintVersion`.
2. `find_apps(action=get_catalog_listing_cost_estimate)` with `listing_id`. It covers compute only, and
   `rateStatus: PLACEHOLDER` marks a launch rate. Tell the user the hourly figure, and that storage is billed apart,
   then wait for a yes (rule 2 in SKILL.md).
3. `find_apps(action=get_blueprint_version_deploy_form)` with `blueprint_id` and the listing's `blueprintVersion` as
   `revision`. Ask only for required fields that have no default. Generated secrets and organization variables are
   not fields.
4. `deploy_app(action=clone_deployment_from_listing)` with `body.listingId`, `body.name` (lowercase letters, digits
   and hyphens, starting with a letter), any `body.parameters`, and an `idempotencyKey`. A refusal lists every
   problem, and nothing is created.
5. Poll `read_deployments(action=get_deployment)` until `status.phase` is `ACTIVE` and `status.readiness` is `READY`,
   then build the URL from `status.endpoints[]` as step 7 below does.

To change the app before it deploys, copy it into the organization's library with
`edit_blueprint(action=clone_blueprint_from_listing)`, and deploy the copy with `deploy_app(action=deploy_blueprint)`.

## Write and run a codebase

For a tool or page you write yourself, don't build a component around it: write it to a codebase and run it with
`manage_codebases(action=deploy_codebase)`, which needs no image, component or blueprint of yours. Only some
organizations have codebases: check the tool list first. The order, the runtimes, the upload of a local folder, the
price and the sharing are in `codebase.md`. In short: `edit_codebase(action=create_codebase)`,
`edit_codebase(action=write_codebase_files)`, price `general.standard.small` (or the profile you pass) with
`read_infrastructure(action=get_compute_profile_pricing)` and wait for a yes, deploy, then poll
`read_deployments(action=get_deployment)`.

Never put the source in a component's `spec.workload.files` or a `command:` heredoc (rule 6 in SKILL.md).

## Deploy your own image, in order

1. `read_deployments(action=list_deployments)`, `read_components(action=list_components)` and
   `read_blueprints(action=list_blueprints)`, so you know what exists.
2. `lookup_reference(action=get_schema)` with `schema_id: "component-document"` returns the whole component document
   schema, and `"blueprint-document"` the blueprint's. Read each once before you write that document: both are long, and
   their `examples` are a web app with a PostgreSQL database that deploy together. `blueprints.md` has another.
3. `read_components(action=validate_component)` with `scope: "PUBLICATION"`, then
   `edit_component(action=create_component)` (`body.slug`, `body.document`), then
   `publish_component(action=publish_component_version)`. A blueprint cannot publish while it names an unpublished
   component revision.
4. `read_blueprints(action=validate_blueprint)`, then `edit_blueprint(action=create_blueprint)` with the whole
   document in `body.document`, then `publish_blueprint(action=publish_blueprint_version)`. Each node names its
   component by `componentRef`, the component's id, and `revision`.
5. Price it: `read_infrastructure(action=get_compute_profile_pricing)` with each node's profile `slug` gives its
   hourly rate per replica. Tell the user the total and that storage is billed apart, then wait for a yes (rule 2 in
   SKILL.md).
6. `find_apps(action=get_blueprint_version_deploy_form)`, then `deploy_app(action=deploy_blueprint)`
   (`body.blueprintId`, `body.revision`, `body.name`).
7. Poll `read_deployments(action=get_deployment)` until `status.phase` is `ACTIVE` and `status.readiness` is `READY`.
   While you wait, `status.progress` names the stage and the node that blocks it, and
   `diagnose_deployment(action=list_deployment_replicas)` shows each node. Then build the URL from
   `status.endpoints[]`: `publicScheme`, then `://`, then `publicHostname`. The field `publicUrl` holds the bare
   hostname.

To change a running app, send the whole document again with `metadata.revision` raised by one
(`edit_component(action=create_component_version)`, `edit_blueprint(action=create_blueprint_version)`), publish, then
call `manage_deployment(action=update_deployment)` with `body.revision`.

## Read a validation answer

- `INCOMPLETE` with an empty `diagnostics` list is the best answer `read_components(action=validate_component)` and
  `read_blueprints(action=validate_blueprint)` give. It means nothing wrong was found. Each `deferred` row is a rule
  the validator did not judge.
- `INVALID` lists every problem with a JSON pointer to the member to fix.
- Validation does not check that a compute profile is offered, or that anything can be placed, even at
  `scope: "DEPLOYMENT"`. Take profile slugs from
  `read_infrastructure(action=list_compute_profiles)`.

## Choose a compute profile that places

- `find_apps(action=get_deploy_readiness)` answering `deployable: true` says a region is online. It does not say a
  given profile fits.
- A node that cannot be placed reads `WAITING_FOR_HOST` in `status.progress.stage`, and its replica reads
  `placementReason: no_eligible_host` in `diagnose_deployment(action=list_deployment_replicas)`. The message says it
  starts "as soon as a host is ready", but no host may be on its way, and a larger profile can wait indefinitely where
  a smaller one places at once.
- If the stage has not moved in three minutes, tell the user. Offer a smaller profile (a new blueprint revision, then
  `manage_deployment(action=update_deployment)`) or `manage_deployment(action=cancel_deployment)`. Don't wait in
  silence.
- `placementReason` can still read `no_eligible_host` after `placementStatus` reads `DECIDED`. Read the status.

## Updates roll every node

`manage_deployment(action=update_deployment)` can give every node a new replica, including nodes the new revision did
not change. A node with a volume is down while the volume detaches and attaches again, which can take minutes. So:

- put every change you can into one revision;
- tell the user the whole app goes down before each update;
- for a few seconds after an update `status.health` can still read `HEALTHY`. Wait for `readiness: READY`.

## Parameters and the deploy form

- A blueprint parameter takes one of `default` (a submitted value replaces it), `generator` (the platform makes a
  secret at deploy) or `from` (an organization variable, a connection, or a fact about the deployer).
- The form can mark a parameter `required: true` when every input it feeds is `required: false`. A deploy that left
  such a parameter out was accepted. Ask the user for it, but don't invent a value to satisfy the form.
- **When a running app needs a value only the person has**, such as an API key, don't ask for it in the chat.
  `configure_deployment(action=create_parameter_request)` with the parameters' names returns a `consoleUrl`: give the
  person that link, and they fill the fields in the Console. `read_deployments(action=get_parameter_request)` then
  says whether each field is set, never its value. A request stays open for seven days.
- **A generated password** is listed by `read_deployments(action=list_deployment_credentials)` without its value. The
  person reveals it in the Console. `manage_deployment(action=reveal_deployment_credential)` answers only an agent
  Musher hosts, for an app that agent deployed.
- You are never shown a secret or a deployment's resolved environment. To confirm what a container received, read
  the app's own start-up lines with `diagnose_deployment(action=list_deployment_log_entries)`.
- A binding is one whole value: a parameter, another node's output, or a literal. It cannot join two sources into
  one string. A component output can be a template over its own endpoints, such as
  `http://${{ self.endpoints.web.privateAddress }}/api`, and a node may bind its own output to its own input. That
  is how an app learns its own public URL.

## Sign-in on an endpoint

An exposure of `visibility: PUBLIC`, `access: RESTRICTED` puts Musher's sign-in in front of an endpoint. With
`viewerIdentity: HEADER` and `viewerClaims: [EMAIL, NAME]`, the app receives `musher-viewer-id`, `musher-viewer-email`
and `musher-viewer-name` on each request (`read_deployments(action=get_endpoint)` lists them under
`forwardedHeaders`).

- A browser is redirected to sign in. A script gets `401`. So you cannot fetch the page to prove it works: report
  the deployment's readiness and the endpoint's `servingStatus`, and say that a person has to open it.
- The endpoint admits `DEPLOYMENT_MANAGERS` by default. `manage_deployment(action=set_endpoint_access_policy)` widens
  it to `ORGANIZATION_MEMBERS`.
- Musher can't let someone outside the organization in yet. Say so if asked, and open the endpoint to everyone
  only when the user asks for exactly that (`codebase.md`, "What isn't available yet").
- Many apps make the first person to sign in their administrator. Tell the user to open the app first.
- Where sign-in is not enforced yet, such a deploy is refused with `VIEWER_ACCESS_NOT_ENFORCED` and nothing starts.

## A language model without a key

`read_settings(action=list_llm_connections)` shows the organization's connections. One with `kind: MANAGED` is served
by Musher and paid from the organization's balance, so an app can have a model with no outside key. Inference is
billed by use: confirm with the user first.

1. Write an `EXTERNAL` component whose one input is a connection
   (`connection: {protocol: OPENAI_CHAT_COMPLETIONS, capabilities: [STREAMING, TOOL_CALLS]}`) and whose outputs
   forward its members: `from: {input: llm, member: baseURL}`, and the same for `apiKey` (with `sensitive: true`)
   and `model`.
2. In the blueprint, declare `llm: {from: "${{ connections.llm.default }}"}` under `parameters`, add a node for the
   component with `bindings: {llm: {parameter: llm}}` and no compute, and bind the app's inputs to
   `{node: llm, output: baseURL}`, `apiKey` and `model`.
3. After the deploy, `read_deployments(action=list_deployment_connections)` shows the selection with
   `provisioning: GRANTED`.

The Catalog's own Open WebUI listing is wired this way. Read any listing's blueprint with
`read_blueprints(action=get_blueprint_version_document)` and its components with
`read_blueprints(action=list_blueprint_version_item_components)`, using the listing's `blueprintId` and
`blueprintVersion`, and copy its conventions.

## Gotchas

- **Three spellings in one call.** `action`, `params` and `idempotencyKey` sit at the top level. Ids and filters in
  `params` are snake_case (`blueprint_id`, `deployment_id`, `event_kind`). Everything inside `params.body` is camelCase
  (`blueprintId`, `componentRef`). `publish_blueprint(action=publish_blueprint_version)` takes
  `params.blueprint_id`; `deploy_app(action=deploy_blueprint)` takes `params.body.blueprintId`.
- **`idempotencyKey`** is 16 to 128 letters, digits, `_` or `-`. A UUID fits. Send one with every write. A tool that
  only reads takes none, and refuses one.
- **List answers differ.** Most are `{"data": […], "meta": {"nextCursor", "hasMore"}}`. Some name the list instead:
  `regions`, `computeProfiles`, `connections`, `models`, `components` (in
  `diagnose_deployment(action=list_deployment_replicas)`). Check the keys before you conclude a list is empty or has
  no more pages.
- **A cursor only fits the sort and filters it came from.** Change either and start again from the first page.
- **Log severity is the stream.** A line an app writes to standard error is `ERROR`, whatever it says. Don't report
  errors from the label alone; read the line.
- **`read_deployments(action=list_deployment_activity)` kinds** look like `deployment.release_applied`. An unknown
  kind returns an empty page, not an error.
- **`status.allowedActions`** covers suspend, resume, retry, cancel and terminate only. Its silence about update,
  restart, redeploy and rollback says nothing.
- **`find_apps(action=search_catalog_listings)`** matches a listing's title and tagline only. Search for the app's
  name, then browse with `find_apps(action=list_catalog_listings)`, before you decide an app is not in the Catalog.
- **A custom domain is only recorded.** `configure_deployment(action=register_custom_domain)` leaves the domain
  `PENDING`: Musher doesn't yet verify it, issue its certificate or serve the app on it. Say so before you call it, and
  tell the person not to move live DNS. The app's own Musher URL works.
- **Plan limits:** in `read_account(action=list_plans)`, a limit of `-1` is unlimited. It doesn't say which plan the
  organization is on.
- **No tool looks up an image's tags.** Ask the user for the tag, or read the registry yourself, before you pin one.
- **A tool is marked destructive as a whole** when any of its actions is, so `deploy_app` and `publish_component`
  carry the mark even for an action that destroys nothing. The server asks you to confirm with the person before
  you call a tool marked destructive. One yes to the whole plan, with what you will publish and deploy and what it
  costs, covers the calls that carry it out; don't ask again for each one.
