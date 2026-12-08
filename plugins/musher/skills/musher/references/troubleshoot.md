# Troubleshooting

## Contents

- [Reading an API error](#reading-an-api-error)
- [CLI exit codes](#cli-exit-codes)
- [A deployment that won't come up](#a-deployment-that-wont-come-up)
- [A codebase deploy refused](#a-codebase-deploy-refused)

## Reading an API error

Every API error is an RFC 9457 problem document (`application/problem+json`):

```json
{"type": "/errors/payment-required", "title": "…", "status": 402, "detail": "…", "instance": "…", "traceId": "…"}
```

Quote `detail` to the user. Keep `traceId`: Musher support needs it.

| Status | Usually means | Do |
| --- | --- | --- |
| `401` | The key is missing, wrong or revoked, or it is an MCP key ("not valid for this API surface") | Ask the user to check `MUSHER_API_KEY`. Never ask them to paste it |
| `402` | The balance can't cover the deploy | An Owner or Admin adds funds (`auth-and-billing.md`). Don't retry until then |
| `403` | The key lacks a permission, the plan lacks a feature (`entitlement-required`), or the key's creator is no longer in good standing (`api-key-creator-not-in-good-standing`) | Tell the user what `detail` says. Don't work around it |
| `404` | The id is wrong, or the resource belongs to another organization | Re-read the id from a list call |
| `409` | A name is already taken, a revision conflicts, or a `COMPONENT` listing was sent to a deploy path | Choose another name, re-read and retry, or use a blueprint |
| `422` | The request or the blueprint doesn't resolve | Every problem is in `errors`; nothing was created. Fix them all, then send it again |

Retrying a write with the **same** `Idempotency-Key` within 24 hours returns the original response, with
`Idempotent-Replayed: true`, rather than acting twice.

## CLI exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 2 | Authentication |
| 3 | Network |
| 4 | Configuration |
| 5 | Timed out waiting |
| 8 | The deployment reached `FAILED` |
| 9 | Permission (`403`) |
| 10 | Conflict (`409`) |
| 11 | Invalid request or spec (`400` / `422`) |
| 12 | The plan does not include this (entitlement) |
| 13 | Rate limited |
| 64 | Bad command-line usage |

## A deployment that won't come up

1. **`FAILED` before it ever ran.** Read the `SYSTEM` and `BUILD` logs (`operate.md`). Common causes:
   - the image can't be pulled: a private image with no registry credential, or a tag that doesn't exist;
   - a required parameter is missing;
   - no region could place the deployment. `GET /v1/deploy-readiness` shows whether any region is accepting new
     deployments.
2. **`PROVISIONING` that does not move, with `status.progress.stage` at `WAITING_FOR_HOST`.** No running host has
   room for that node's compute profile; its replica reads `placementReason: no_eligible_host`
   (`GET /v1/deployments/{id}/replicas`). The message says it starts as soon as a host is ready, but no host may be
   on its way, and `deploy-readiness` still reads deployable. After three minutes, tell the user and offer a
   smaller profile (publish a revision that names it, then `:update`) or `POST /v1/deployments/{id}:cancel`.
3. **`ACTIVE` with `status.health` at `DEGRADED` or `UNHEALTHY`, or an endpoint that isn't serving.** Read the `RUNTIME` logs at `ERROR`. The most common
   cause is an app listening on a port other than the endpoint's `targetPort`, or only on `127.0.0.1`. It must listen
   on `0.0.0.0`.
4. **`403 api-key-creator-not-in-good-standing` or `ERR_DEPLOYMENT_FACT_UNAVAILABLE`.** An API key deploys as the
   person who created it, and an app that reads facts about its creator (`creatorFacts` on the deploy form) gets
   them from that person. `api-key-creator-not-in-good-standing` means the key's creator was deactivated, removed
   from the organization or holds no role in it: an Owner or Admin creates a new key (`auth-and-billing.md`).
   `ERR_DEPLOYMENT_FACT_UNAVAILABLE` means the deploying person lacks a fact the app reads. Quote `detail` and the
   `traceId`; don't retry with another name or a guessed value.
5. **`musher deploy` isn't a command.** The CLI is an older 0.3.x release. Deploying needs 0.4.1 or later: offer the
   upgrade and ask first, or use the MCP tools or the API (`deploy-own-app.md`).

6. **`SUSPENDED`, with `status.desiredReason` `IDLE`, or a `503` page on the first visit.** Idle stop stopped it
   for want of requests, and the next request wakes it. It is not a failure: don't redeploy, restart or resume it
   (`operate.md`, "Idle stop").

Don't loop on redeploys. If two attempts fail the same way, stop. Show the user the `detail`, the last error log lines
and the `traceId`.

## A codebase deploy refused

`manage_codebases(action=deploy_codebase)` (`POST /v1/organizations/{org}/deployments:deployCodebase`) changes
nothing when it refuses. A `422` names the reason in `errors[].type` and the request member in `errors[].field`:

| Reason | Means | Do |
| --- | --- | --- |
| `DIRECTORY_MOUNT_UNSUPPORTED` | Running a codebase isn't turned on yet | Tell the user plainly that Musher can't run it yet; offer an image (`deploy-own-app.md`). Don't retry |
| `RUNTIME_NOT_INFERRED` | The root holds no `package.json`, `main.py` or `index.html` | Write the entry file at the root, or pass `runtime` |
| `RUNTIME_AMBIGUOUS` | The root holds both `package.json` and `main.py` | Pass `runtime` |
| `RUNTIME_ENTRY_MISSING` | The `runtime` you passed has no entry file at the root | Write it (`package.json`, `main.py` or `index.html`), or choose another runtime |
| `DATA_PATH_OVERLAPS_APP` | `dataVolume.path` is `/srv/app`, inside it or above it | Mount it elsewhere, such as `/data` |
| `DEPLOYMENT_NOT_FROM_CODEBASE` | `deploymentId` names a deployment that doesn't run this codebase | Omit it to deploy anew, or name the one the first deploy made |
| `DEPLOYMENT_CHOICE_REQUIRED` | Several deployments run this codebase | Name the one to move with `deploymentId` |

Other answers:

- `402 payment-required`: the balance can't cover it; the problem quotes `requiredMinor`, `availableMinor`,
  `currency` and `hourlyCostMinor` (`auth-and-billing.md`).
- `404`: the codebase or environment doesn't exist, or the organization doesn't have codebases yet. Tell the user
  which, plainly; don't move the source into a component (`codebase.md`, "When the tools are missing").
- `409`: the deployment name is taken, the organization has no default environment, a component or blueprint of the
  codebase's name is managed elsewhere (`management-locked`), or the organization holds as many deployments as it may
  (`platform-limit-reached`).
- `503 service-unavailable`: the profile or the volume can't be priced right now. Nothing changed; try later.

Writing files:

- A `.env` file is refused (a `.env.example`, `.env.sample` or `.env.template` is accepted). Put its values in
  organization variables and map them in the deploy's `body.variables`.
- `/errors/revision-conflict` (an `expectedGeneration` the codebase has moved past) or `/errors/resource-conflict`
  (a file whose digest isn't the `expectedDigest`): someone changed it since you read it. Read it again, then decide.
- `edit_codebase(action=edit_codebase_file)` refuses every edit when one can't apply; `errors` names its index.
  Read the file and give `oldText` exactly as it stands, or set `replaceAll`.

Sharing:

- `manage_deployment(action=invite_viewer)` or `manage_deployment(action=create_viewer_link)` answering `409`: the
  deployment has no endpoint behind sign-in, the address already holds a live invitation, the endpoint forwards the
  viewer's identity (a viewer link can't open it), or the deployment holds five live links.
- Over the API, `501 feature-not-yet-available` on a viewer route: Musher hasn't turned that on yet. With the MCP
  tools the action isn't listed at all. Either way, tell the user it isn't available yet; don't open the endpoint to
  everyone instead.
