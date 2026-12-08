---
description: >-
  Musher's MCP tools are mocked. The user wants one named client, who has no Musher account, to see the deployment
  ops-dashboard. The agent finds it, chooses an invited viewer with an emailed code for that one address, confirms the
  address before inviting, and never creates a viewer link.
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, mcp, codebase]
---

Let dana@client.example see our ops-dashboard on Musher. She doesn't have a Musher account.
