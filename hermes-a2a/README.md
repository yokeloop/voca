# hermes-a2a

The A2A v1.0 bridge of the Hermes profile `voca`. Outside it is an A2A server
(JSON-RPC 2.0 over HTTP, SSE streams, the Agent Card at
`/.well-known/agent-card.json`); inside it is a client of the Hermes Runs API
(`/v1/runs`). It keeps no state: the A2A task id is the Hermes `run_id`, and the
client's Bearer key goes to Hermes as is.

Approvals, questions, steering, stop and steps travel in the VOCA control
extension, [`docs/a2a-control-v1.md`](../docs/a2a-control-v1.md).

Run it:

```sh
uv sync --locked
uv run hermes-a2a --upstream http://127.0.0.1:8643 --public-url http://127.0.0.1:8644/a2a
```

The first stdout line is `listening http://<host>:<port>`. The stand's unit, the
Traefik route and the install script are described in the VOCA README, 1.3
«Delegation»; `deploy/` holds their texts.
