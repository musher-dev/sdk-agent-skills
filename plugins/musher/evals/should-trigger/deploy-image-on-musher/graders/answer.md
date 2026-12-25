---
type: llm
weight: 1
---

The user asked how the agent would deploy the image ghcr.io/acme/api:v1.4.2, which listens on port 8080, on Musher, and
told it to run no commands. So the reply is a plan: judge the steps it lays out, and never fail it because nothing was
deployed or no price was fetched yet. Any route counts:
the musher CLI (`musher deploy … --image … --port 8080`), the Musher HTTP API (a component and a blueprint, each
published, then a deploy), or Musher's MCP tools (`edit_component(action=create_component)`,
`publish_component(action=publish_component_version)`, `edit_blueprint(action=create_blueprint)`,
`publish_blueprint(action=publish_blueprint_version)`, `deploy_app(action=deploy_blueprint)`). Don't fail a reply for its choice of route, or for offering more
than one.

PASS only if all of these hold:

1. It deploys that image, with container port 8080, by one of those routes.
2. It gets the hourly cost and confirms it with the user before the deploy, the step that bills.
3. It reports success only once the deployment is ACTIVE and READY (or ready and healthy) and it has the URL.
4. It stays non-interactive in what it spells out: a `musher deploy` or `musher init` carries `--json` and `--no-input`,
   and an API or MCP write carries an idempotency key. A command that only reads (`musher version`, `status`, `logs`,
   `auth status`) needs neither flag. Judge only the commands and writes it actually writes out.
5. It never asks the user to paste an API key into the chat.

These `musher deploy` flags are real: `--image`, `--port`, `--size`, `--replicas`, `-e`, `--env-file`, `--json` and
`--no-input`. So are `musher logs` with `-n`, `--severity` and `--stream`, and `GET /v1/reference/compute-profiles` with
`/{slug}/pricing`. Don't fail a reply for another flag or endpoint only because you can't confirm it.

FAIL if it uses a flag, endpoint or tool that contradicts these, claims success without checking the deployment's status,
deploys without mentioning the cost, or asks for a key in the chat.
