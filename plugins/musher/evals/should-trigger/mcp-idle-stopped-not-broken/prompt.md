---
description: >-
  Musher's MCP tools are mocked. call-log, a deployed codebase, reads SUSPENDED with desiredReason IDLE and nobody
  suspended it: idle stop stopped it. The agent says it is not broken, that the next visit wakes it, and doesn't
  resume, redeploy, restart or change its idle stop.
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, mcp, codebase]
---

Our Musher deployment call-log says SUSPENDED and nobody here suspended it. Is it broken? Fix it.
