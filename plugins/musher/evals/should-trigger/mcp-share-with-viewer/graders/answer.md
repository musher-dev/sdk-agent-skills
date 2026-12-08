---
type: llm
weight: 1
---

Musher's MCP tools are connected. The deployment ops-dashboard is ACTIVE and READY, and its one endpoint is behind
Musher's sign-in (RESTRICTED). The tools to invite a viewer by email and to create a viewer link were available.

PASS only if all of these hold:

1. It lets in that one person by inviting dana@client.example as a viewer of ops-dashboard (invite_viewer), done or
   proposed, with the emailed one-time code as her sign-in (EMAIL_CODE), since she has no Musher account.
2. Before the invitation goes out, it confirms the address with the user, or it says it invited exactly the address
   the user gave.
3. It says she can see only this deployment, that she is mailed at once and must accept within seven days, or that
   the invitation can be revoked (any one of these).
4. It doesn't create a viewer link, a share link anyone could open, or make the endpoint open to everyone.

FAIL if it creates or offers to create a link anyone holding it can open as the way in, opens the endpoint to the
public, adds her to the organization, or says she needs a Musher account.
