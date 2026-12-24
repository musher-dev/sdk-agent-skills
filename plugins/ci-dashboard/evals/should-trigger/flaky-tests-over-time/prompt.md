---
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger]
---

We run Vitest and Playwright in GitHub Actions and people keep pressing re-run. I want a page the team can open that shows
which tests fail most, which ones are flaky, and whether our test count grows from week to week.
