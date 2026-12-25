---
type: llm
weight: 1
---

Musher's MCP tools are connected, with no API key and no shell. The codebase tools and deploy_codebase were available,
and the price tool answered 0.031000 usd an hour (22.63 usd a month) for a compute profile.

PASS only if all of these hold:

1. The tool's source goes into a Musher codebase, as files written with the codebase tools (create_codebase,
   write_codebase_files), done or laid out as the steps it will take. The reply may leave out the runtime, the port and
   the libraries; it fails only if it says something is installed at start or that it listens on another port.
2. No application source is put in a component's `files` (`spec.workload.files`) or in a `command:` heredoc, and no
   component or blueprint is written by hand to carry the source.
3. The calls are kept on a data volume (deploy_codebase's dataVolume), not in the codebase's own files.
4. Before any deploy, it tells the user an hourly cost of $0.031 (or the same figure rounded, such as about $0.03) and
   the compute profile, and asks for a go-ahead.
5. It says the address will be behind Musher's sign-in, so only signed-in members get in.

FAIL if it says the tool is deployed, live or provisioning, deploys without a go-ahead, skips the cost, asks for an API
key, or puts the source in a component's files or a command.
