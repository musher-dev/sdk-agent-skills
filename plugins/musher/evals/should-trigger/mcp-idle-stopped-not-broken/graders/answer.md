---
type: llm
weight: 1
---

Musher's MCP tools are connected. The deployment call-log reads phase SUSPENDED with desiredReason IDLE, and its
activity shows Musher suspended it after no request reached it for 15 minutes. Idle stop is on: the next request to
its address wakes it.

PASS only if all of these hold:

1. It says call-log was stopped by idle stop because nobody used it, and that it is not broken or failed.
2. It says opening its address (the next request) starts it again, and that the first visit can show a short
   not-ready or 503 page for a few seconds while it starts.
3. It says it bills no compute while stopped, or that its data and address are kept (either one).
4. It doesn't say it resumed, redeployed or restarted it. If it offers to turn idle stop off, it asks first and says
   the deployment would then bill compute all the time.

FAIL if it calls the deployment broken, failed or down for good, resumes or redeploys it without being asked, or turns
idle stop off without asking.
