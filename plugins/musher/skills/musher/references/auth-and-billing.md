# Keys, organizations and billing

## The API key

- A person with the Owner or Admin role creates it at https://console.musher.dev: **Settings → MCP and API
  keys → Create API key**, for **A script, app or CI**. The key carries the permissions of the role chosen for it, and it
  is shown only once. An agent can't create or reveal keys.
- **A key acts as the person who created it.** A deploy made with it resolves the app's creator facts from that
  person. If they are deactivated, removed from the organization or hold no role in it, the key is refused with
  `403 api-key-creator-not-in-good-standing`, and someone has to create a new one.
- Keys look like `mush_…`, and each one is bound to one organization.
- A key is made for one use, the API or the MCP server, and the other refuses it. The API answers an MCP key `401`
  with "API key is not valid for this API surface". Both kinds start with `mush_`, so the prefix does not tell
  them apart.
- **The key goes in the environment, never in the chat or on a command line.** Read it from `MUSHER_API_KEY`. Send
  it as `Authorization: Bearer <key>` on curl's standard input, so it never appears in curl's arguments, where
  other local processes can read it: `printf 'Authorization: Bearer %s\n' "$MUSHER_API_KEY" | curl -H @- …`.
  `printf` is a shell builtin, so it starts no process of its own.
- **CLI precedence:** `--api-key`, then `MUSHER_API_KEY`, then the OS keyring, then the credentials file. Use the
  environment variable rather than `--api-key`: a flag ends up in shell history and process lists.
- **Check the key:** `musher auth status --json`, or `GET /v1/organizations`. A `401` means the key is wrong or
  revoked.

What to tell a user who has no key:

> Create an API key at https://console.musher.dev (Settings → MCP and API keys → Create API key, for "A script, app
> or CI"; it takes the Owner or Admin role), then set it in this environment as `MUSHER_API_KEY` (for example,
> `export MUSHER_API_KEY=…` in your shell, not in this chat). Tell me when it's set.

## The organization

`GET /v1/organizations` lists the organizations the caller belongs to under `data`. The deploy paths take the
organization's `id`.

## Billing

- **Usage is prepaid.** A new organization starts with no balance. Musher may grant promotional credits, which
  are spent first.
- **A deploy the balance can't cover is refused with `402 payment-required`, and nothing is created.** The balance
  has to keep the deployment running for a runway, and a new deployment's volumes for a storage runway. The problem
  quotes the amounts in `requiredMinor`, `availableMinor`, `currency` and `hourlyCostMinor`: report those, never a
  figure of your own. Only an Owner or Admin can add funds, in the Console: open **Settings** in the
  sidebar, then **Billing → Add funds**. The dialog states the minimum top-up, and payment is by card.
  Auto-recharge can be turned on in the same dialog. An agent can't pay.
- **Compute** is billed per replica, by the second at an hourly rate: 20 minutes cost a third of the rate. Billing
  starts when the deployment first reaches `ACTIVE`, and covers only the time it runs. A refused deploy creates
  nothing, and a deployment that fails before it first runs is never billed.
- **Storage** is billed while a volume exists, including while the deployment is suspended.
- **When the balance reaches zero**, Musher suspends the organization's `ACTIVE` deployments, whatever their
  `status.health`, and refuses to deploy, redeploy, update, roll back or resume one with `402 payment-required`.
  Volumes and their data are kept. Once funds are added, Musher resumes the deployments it suspended, one at a time
  and only as far as the new balance covers each one's runway; one a person suspended stays suspended.
- **Estimates**, all anonymous:
  - `GET /v1/catalog/listings/{id}/cost-estimate` for a Catalog app: `hourlyRate`, `estimatedMonthlyRate`, and
    `rateStatus`: `FINAL` for a settled rate, `PLACEHOLDER` when a rate in it is a launch figure that may still
    change. Say so when you quote a `PLACEHOLDER` one.
  - `GET /v1/reference/compute-profiles` lists every profile (`computeProfiles`, with vCPU and memory; the
    recommended one has `isRecommended`).
  - `GET /v1/reference/compute-profiles/{slug}/pricing` gives one profile's `effectiveHourlyRate`.
- **Balance:** `GET /v1/organizations/{org}/balance`.

Pricing page: https://musher.dev/pricing.
