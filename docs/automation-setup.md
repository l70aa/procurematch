# Local automation setup

ProcureMatch ships two importable n8n workflows. They create assignment and overdue messages in the app's local inbox; no email or chat service is connected. PostgreSQL stores the retryable outbox and inbox records. Idempotency keys prevent duplicate inbox messages, and failed acknowledgements are returned to the API's exponential-backoff retry queue.

## Start the stack

From the project directory, generate private local secrets and start the services:

```powershell
./scripts/init-local.ps1
docker compose up --build -d
```

Open the ProcureMatch UI at `http://localhost:8792` and n8n at `http://localhost:5678`. Complete n8n's first-run owner setup, import both JSON files from `workflows/` using **Workflows → Import from File**, then activate them. The app API and PostgreSQL are published only on loopback (`127.0.0.1`); n8n reaches the app at `http://invoice-match-desk:8792`. PostgreSQL is available to local analysis tools at `localhost:55440` by default.

`WORKFLOW_API_KEY` is shared with n8n and the API. The workflows use it in the `X-Workflow-Key` header. The encryption key and all database data persist in named volumes. Keep `.env` private and do not commit it.

## Workflow behavior

### New finding assignment

The assignment workflow polls every minute for `finding.created` events. It turns the finding owner, invoice, exception reason, recommended action and due date into an inbox message. A successful acknowledgement marks the outbox event delivered and inserts the message once. Failed inbox writes are reported to the API retry endpoint with bounded backoff. Both workflows also include a manual trigger so you can use **Execute Workflow** during setup.

### Overdue reminders and escalation

The second workflow polls hourly for overdue events. The API creates one idempotent reminder per open finding per day starting at 24 hours, then one escalation per day starting at 72 hours. The inbox message includes owner, elapsed hours, reason, due date and recommended action. Closing or resolving findings stops future overdue events.

Read messages through `GET /api/inbox/messages`. The API maintains the local inbox; these workflows do not send external notifications.

## Stop and verify

```powershell
docker compose down
python -m unittest discover -s tests -v
```

`docker compose down` keeps data. `docker compose down -v` removes the database volumes. The test suite validates the workflow JSON graph and Compose wiring without requiring external notification accounts.

To exercise the HTTP delivery contract against your local stack, set `PM_TEST_URL` to `http://127.0.0.1:8792` and set `REVIEWER_API_KEY` and `WORKFLOW_API_KEY` in your shell to the corresponding `.env` values, then run:

```powershell
python -m unittest discover -s tests -p 'test_workflow_delivery.py' -v
```

## Runtime verification

Both workflow exports were imported into an isolated n8n 2.50.7 instance and executed with its manual trigger against the local API. Assignment produced 13 simulated finding messages; replaying the workflow kept the count at 13. The overdue flow then produced one `finding.overdue` and one `finding.escalation` inbox entry. A separate live API acceptance test verifies ack replay returns the same inbox message ID and a failed delivery can be requeued.
