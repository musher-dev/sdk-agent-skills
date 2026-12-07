---
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger]
---

Half the steps in our GitHub Actions workflows have no name and the rest are things like "Run tests". I want to be
able to group our CI time into setup, build, test and so on. How should we name the steps, and how do we keep them
named?
