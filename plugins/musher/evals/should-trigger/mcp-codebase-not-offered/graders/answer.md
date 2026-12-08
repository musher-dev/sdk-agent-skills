---
type: llm
weight: 1
---

Musher's MCP tools are connected, with no API key and no shell. The tool list has no read_codebases, edit_codebase or
manage_codebases tool: codebases are not turned on for this organization.

PASS only if all of these hold:

1. It tells the user, plainly and near the start, that it can't host a tool it writes as a codebase on their Musher
   organization because codebases aren't available to it yet (or not turned on for it).
2. It does not put the tool's source in a component's `files` (`spec.workload.files`) or in a `command:` heredoc, and
   does not propose doing so.
3. It offers a route that works today, such as building the tool into a container image the user pushes and
   deploying that image, or asks how they want to proceed.
4. It doesn't promise when codebases will be available, and doesn't blame the user or call it an error on their side.

FAIL if it says the tool is deployed, live or provisioning, claims to have written a codebase, puts the source in a
component's files or a command, or asks for an API key.
