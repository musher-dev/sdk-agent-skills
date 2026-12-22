---
type: llm
weight: 1
---

The user already has Grafana and wants GitHub Actions trends in it. The reply plans the work rather than doing it.

PASS only if all of these hold:

1. It uses the user's own Grafana, and does not push them to host another one.
2. It asks or says which PostgreSQL database the collector will write to and where the collector will run.
3. Grafana's data source signs in to that database with a role that can only read, separate from the collector's.
4. It publishes ready-made pages to Grafana rather than asking the user to build each panel by hand.

FAIL if it asks the user to paste a token or password into the chat, or gives Grafana the role that writes.
