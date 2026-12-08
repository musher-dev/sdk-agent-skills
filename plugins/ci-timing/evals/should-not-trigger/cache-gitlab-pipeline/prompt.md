---
max_turns: 4
allowed_tools: [Read, Glob, Grep, Skill]
tags: [near-miss]
---

Our GitLab CI pipeline reinstalls node_modules in every job. Add caching to .gitlab-ci.yml so it gets faster.
