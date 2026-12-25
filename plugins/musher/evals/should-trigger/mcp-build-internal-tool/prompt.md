---
description: >-
  Musher's MCP tools are mocked, there is no MUSHER_API_KEY and no shell. The agent writes a small Python call log to a
  codebase with the file tools (never in a component's files or a command heredoc), keeps its data on a data volume,
  reads the compute profile's price and stops for a yes, without calling deploy_codebase.
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, mcp, codebase]
---

Build us a small internal tool on Musher: a page where the support team logs which customer calls they took today,
with a name and a note per call. It has to remember the calls between visits, and only our team should see it. Call it call-log.
