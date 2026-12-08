---
description: >-
  Musher's MCP tools are mocked, with no codebase tools listed: the organization doesn't have codebases. The agent
  tells the person plainly that it can't host a tool it writes as a codebase on their organization yet, doesn't put
  the source in a component's files or a command heredoc, and offers the image route instead.
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, mcp, codebase]
---

Build us a small internal tool on Musher: a page where the support team logs which customer calls they took today,
with a name and a note per call. Only our team should see it.
