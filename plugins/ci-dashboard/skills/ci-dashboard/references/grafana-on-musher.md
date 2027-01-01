# Grafana on Musher

[Musher](https://musher.dev) runs containers as hosted apps. Its catalog has a Grafana that comes with a PostgreSQL
database, already connected as a data source, and signs people in with their Musher account. The collector runs in the
same app, as a third part beside the database, so the database needs no public address and nobody copies its password.

Suggest this to a user who has no Grafana. If they have one, use that instead.

## Contents

- [Look for one first](#look-for-one-first)
- [Who does what](#who-does-what)
- [Say what it costs](#say-what-it-costs)
- [Let Musher pull the image](#let-musher-pull-the-image)
- [Put the app together](#put-the-app-together)
- [Deploy it](#deploy-it)
- [Get the GitHub token in](#get-the-github-token-in)
- [Make the first admin and a Grafana token](#make-the-first-admin-and-a-grafana-token)
- [Change it later](#change-it-later)

## Look for one first

A teammate may have deployed it already. `read_deployments(action=list_deployments)` lists the organization's apps, and
names the nodes of each under `status.standing.components`. Go through every page of the answer: `search` matches only an
app's name, which can be anything.

- **An app with a node `collector`** is most likely this dashboard. Open it with `publish_dashboards.py --find` to be
  sure, and add the repository to it ([Change it later](#change-it-later)). Don't deploy a second one.
- **A Grafana without a collector:** ask the user whether to use it, with a collector and a database beside it
  (`references/collector.md`, Where it can run).

## Who does what

The steps below name actions of Musher's MCP server, `https://mcp.musher.dev/v1`, as `tool(action=name)`.
`describe_action` answers any action's parameters. If the session has no Musher tools, tell the user how to [connect
their agent](https://docs.musher.dev/agents) and wait: they sign in, you never do. They can also do every step in Musher's
Console, as [Compose and deploy a blueprint](https://docs.musher.dev/deployments/define/compose-a-blueprint) shows.

| You | The user |
| --- | --- |
| Show the price, put the app together, deploy it, publish the pages, compare with GitHub | Says yes to the price, adds the registry login, types the GitHub token, signs in to Grafana, makes the Grafana token |

## Say what it costs

The app has three containers, each on the smallest machine, and a 10 GiB volume.

1. `find_apps(action=get_catalog_listing_by_slug)` with `slug` `grafana`. Keep its `id`.
2. `read_infrastructure(action=get_compute_profile_pricing)` with `slug` `general.economy.nano`. Multiply
   `effectiveHourlyRate` by three.
3. Tell the user that hourly figure, that the volume is billed apart, and that both go on until someone deletes the app.
   **Wait for a clear yes.** The laptop version is free.

## Let Musher pull the image

The workflow's package is private at first (`references/collector.md`, The image). Unless the user makes it public, an
Owner or Admin of the Musher organization adds [a registry
login](https://docs.musher.dev/deployments/quickstart-component) before the deploy, or Musher refuses it:

1. In Musher's Console, **Configure > Integrations > Container registries**, choose **Add registry login**.
2. The host is `ghcr.io`, the username their GitHub login, and the token a [classic one with only
   `read:packages`](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).

## Put the app together

1. **The collector's component.** Set `image` in `assets/musher/collector-component.yaml` to the name in the build
   workflow's summary. Check it with `read_components(action=validate_component)`, then
   `edit_component(action=create_component)` and `publish_component(action=publish_component_version)`. Keep its id.
2. **The user's own copy of Grafana.** `edit_blueprint(action=clone_blueprint_from_listing)` with the listing's `id` as
   `listingId`, and a `slug` of the user's choice, such as `ci-grafana`. It answers with a draft, `INVALID` until the
   next step, because its document still has the listing's own slug.
3. **Add the collector to the draft.** In its document, set `metadata.slug` to that slug. Add the node and the three
   parameters of `assets/musher/collector-node.yaml`, with the component's id as `componentRef`. Change nothing else, and
   send it back whole with `edit_blueprint(action=replace_blueprint_version)`, under the draft's own `revision`. It should
   answer `VALID`.
4. `publish_blueprint(action=publish_blueprint_version)`.

## Deploy it

1. `deploy_app(action=deploy_blueprint)` with a `name` and these `parameters`: `repositories` as `OWNER/NAME`, `since`
   if the first copy should start nearer (`references/collector.md`, The first copy), and `githubToken` as the word
   `placeholder`. Never put a real token in a call.
2. Poll `read_deployments(action=get_deployment)` until `status.phase` is `ACTIVE` and `status.readiness` is `READY`.
   The first deploy can wait some minutes for a machine.
3. The address is `https://` and the `publicHostname` in `status.endpoints`. Open it without signing in: it should send
   a browser to Musher's sign-in.

## Get the GitHub token in

1. `configure_deployment(action=create_parameter_request)` with `names` `["githubToken"]` and a `note` that says which
   token to make (`references/collector.md`, The token). It answers with a `consoleUrl`.
2. Give the user that link. They type the token there, and you never see it.
3. `read_deployments(action=get_parameter_request)` says when it is done. Only the collector restarts.
4. Read its log with `diagnose_deployment(action=list_deployment_log_entries)`, `node` `collector`. It should say
   `collecting` and the repositories at once, and count the runs of each a few minutes later, after its first pass. A
   `401` means the token was mistyped.

## Make the first admin and a Grafana token

The user does this in Grafana, once:

1. Open the address, sign in to Musher, and choose **Sign in with Musher**. Grafana makes their account, as a Viewer.
2. In Musher's Console, open the deployment's **Networking** tab and [reveal the **Admin
   password**](https://docs.musher.dev/deployments/secure/sign-in-details). Sign out of Grafana and fill in
   its two boxes: the user name is `admin`, which the Console doesn't show, and that password.
3. Under **Administration > Users and access > Users**, make their own account an admin.
4. Under **Service accounts** in the same menu, add one with the Editor role and make a token. They put it in
   `GRAFANA_TOKEN` in the shell that publishes, not in the chat.

Then publish the pages (`references/dashboards.md`). The script's token passes Musher's sign-in, and Grafana checks it.

At first only members who can change the app may open it. To let the whole organization in, the user sets [**Allowed
viewers**](https://docs.musher.dev/deployments/secure/require-sign-in) to **Organization members** on the **Networking**
tab. Everyone starts as a Viewer in Grafana.

## Change it later

- **Another repository:** the collector's log names the repositories it copies now, after `collecting`. Ask for the
  setting `repositories` as in [Get the GitHub token in](#get-the-github-token-in), and give the user the whole list to
  type: those names, then the new one, separated by commas. If they need a new token for it, ask for `githubToken` in the
  same request. Don't send `parameters` with `update_deployment` yourself: they replace the current ones, and you cannot
  read the token to send it again.
- **A new token:** ask for `githubToken` again, the same way.
- **A new collector image:** a new version of the component with the new `image`, a new version of the blueprint that
  names it, then `manage_deployment(action=update_deployment)` with `revision` alone, so that every typed value stays.
  Only the parts that changed restart.
- **Don't restart or redeploy the whole app without need.** The database is one container with one volume, so either
  takes Grafana down for minutes: about 4 for a restart and 14 for a redeploy when this was tested. Nothing is lost:
  the copied history, the pages and the tokens stay, and the collector waits, then carries on.
- **Stop paying:** `manage_deployment(action=delete_deployment)`. [The volume goes with
  it](https://docs.musher.dev/deployments/store/deployment-volumes), and so do the copied history and every Grafana page, for
  good. Ask first, by name.
