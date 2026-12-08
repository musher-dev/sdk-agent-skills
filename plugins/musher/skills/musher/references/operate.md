# Operating a deployment

Every path below takes `Authorization: Bearer <key>`, sent on standard input as SKILL.md shows
(`printf 'Authorization: Bearer %s\n' "$MUSHER_API_KEY" | curl -H @- …`). Send an `Idempotency-Key` header with
every `POST`.
The deployment id is `metadata.id` in any deployment response. To look one up by name, use
`GET /v1/organizations/{org}/deployments:byName?name=<name>`.

## Status

- **API:** `GET /v1/deployments/{id}`. Read `status.phase`, which is one of `DRAFT`, `PROVISIONING`, `ACTIVE`,
  `FAILED`, `SUSPENDED` or `DELETED`. `status.health` (`HEALTHY`, `DEGRADED` when some replicas aren't ready,
  `UNHEALTHY` or `UNKNOWN`) and `status.readiness` add detail, and
  `status.error` explains a failure. `status.progress` names the stage a deploy has reached and the node that
  blocks it. `status.allowedActions` covers suspend, resume, retry, cancel and terminate only: it says nothing about
  restart, redeploy, rollback or update.
- **Per node:** `GET /v1/deployments/{id}/replicas` gives each node's rollout stage and each replica's placement.
  `GET /v1/deployments/{id}/activity` is the timeline, newest first.
- **CLI:** `musher status <name> --json`. Add `--conditions` or `--replicas` for more detail, and `--watch` to follow it.
- **List:** `GET /v1/organizations/{org}/deployments`, or `musher list --json`.

## URLs

`GET /v1/organizations/{org}/deployments/{id}/endpoints`. Each entry's `publicUrl` holds the bare hostname: put
`publicScheme` and `://` in front of it before you give it to the user. `servingStatus` says whether it is serving
yet. An endpoint whose `access.mode` is `RESTRICTED` answers a script `401` and sends a browser to sign in.

## Logs

- **API:** `GET /v1/deployments/{id}/log-entries`, newest first. You can filter with `stream` (`RUNTIME`, the
  default; `BUILD`; or `SYSTEM`), `severity` (`DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`), `search`, `node`
  and `limit`. Page through with `cursor`. A cursor only works with the filters it came from; changing a filter
  returns `400 invalid-cursor`.
- **CLI:** `musher logs <name>`. Useful flags: `-n 200`, `--severity ERROR`, `--stream BUILD` and `-f` to follow.
- A deploy that fails before it runs usually explains itself in the `SYSTEM` or `BUILD` stream, not `RUNTIME`.
- `severity` is the stream, not the app's level: every line an app writes to standard error is `ERROR`. Read the
  line before you call it an error.

## Actions

| Action | API | Body | Note |
| --- | --- | --- | --- |
| Restart replicas | `POST /v1/deployments/{id}:restart` | `{}` or `{"nodeNames": ["web"]}` | Same image and config |
| Redeploy | `POST /v1/deployments/{id}:redeploy` | `{}` | A fresh placement on the same configuration |
| Roll back | `POST /v1/deployments/{id}:rollback` | `{"recordId": "…"}` | `recordId` from `GET /v1/deployments/{id}/releases`, an entry with `isRollbackEligible` |
| Suspend | `POST /v1/deployments/{id}:suspend` | `{"reason": "…"}` | Stops replicas and compute billing; volumes are kept and still billed |
| Resume | `POST /v1/deployments/{id}:resume` | | Goes back to `PROVISIONING` |

Confirm with the user before suspending, rolling back or redeploying: each one interrupts the running app. The CLI has
no commands for these actions; use the API, or the deployment's page in the Console.

## Idle stop

A deployment with idle stop on is suspended after its window (15 minutes unless set) passes with no request, and
bills no compute while stopped. Its volumes, configuration and URL are kept. The next request to its URL wakes it.
A deployed codebase has it on where the organization has idle stop (`codebase.md`).

Idle stop is not on for every organization. Where it isn't, the API's idle-stop routes answer `404` and
`manage_deployment` doesn't list `manage_deployment(action=set_deployment_idle_stop)`: tell the user it isn't available
to them yet, and that a running deployment keeps billing until it is suspended. Don't build a schedule that
suspends and resumes it in its place.

- **An idle-stopped deployment is not down.** It reads `status.phase` `SUSPENDED`, with `status.desiredReason`
  `IDLE`. The first request after it stops gets Musher's `503` page while it starts, for a few seconds; a reload then
  reaches it. Don't redeploy, restart or resume it, and don't report an outage. Tell the user it was stopped for
  being idle and that opening the URL wakes it.
- **Read it:** `GET /v1/deployments/{id}/idle-stop`. `status` is `OFF`, `WATCHING`, `STOPPED`, `WAKING` or `RETIRED`;
  `wakesToday` and `dailyWakeCap` count wakes. Past the cap it stays stopped until the next day (UTC). It also
  stays stopped when the balance can't keep it running.
- **Change it:** `POST /v1/deployments/{id}:setIdleStop` with `{"enabled": true}` or `false`, and optionally
  `windowMinutes`; with the MCP tools, `manage_deployment(action=set_deployment_idle_stop)` (it answers the same
  setting). Refused for a deployment that runs a worker, a scheduled job or a TCP or UDP endpoint, naming the node. Turning it off while the
  deployment is stopped leaves it stopped until a request or a resume. Confirm with the user first: off, it bills
  compute around the clock.
- To keep a deployment stopped whatever comes in, suspend it instead.

## Updating

- **Your own app:** run `musher deploy` again with the same name. It updates the deployment in place and keeps its
  URL. An unchanged file does nothing; `--force` rolls it anyway.
- **A blueprint you own, through the API:** create and publish the next revision, then
  `POST /v1/deployments/{id}:update` with `{"revision": <n>}`. An update gives every node a new replica, changed
  or not, and a node with a volume is down while the volume detaches and attaches again, which can take minutes. Put your changes in
  one revision, and tell the user before you send it.
- **A Catalog app:** change it in the Console. Copying it into the organization's library first
  (`POST /v1/organizations/{org}/blueprints:cloneFromListing`) makes it a blueprint you own (`blueprints.md`).
