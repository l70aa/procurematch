# ProcureMatch

A three-way invoice review workspace built with Python, PostgreSQL, n8n, and Power BI.

**The demo case:** A supplier billed **$5,200** against a **$5,000** purchase order, while the warehouse had received **80 of 100 units**. Posting the remaining receipt clears the quantity issue. The price exception stays open until the supplier sends a correction. Finance approves the corrected **$5,000** invoice, and both revisions remain in the audit trail.

[Watch the narrated demo](docs/procurematch-demo.mp4) · [Run locally](#run-locally) · [Verification](docs/VERIFICATION.md)

```mermaid
flowchart LR
  A[Orders, receipts, and invoices] --> B[Python intake]
  B --> C[(PostgreSQL matching)]
  C --> D[Review and approval]
  D --> E[Approved CSV]
  C --> F[n8n team inbox]
  C --> G[Power BI reporting]
```

## n8n workflows

**Finding assignment** claims new findings and routes them to the local inbox. Failed deliveries go through the retry branch. [Workflow JSON](workflows/finding-assignment.json)

[![n8n editor showing assignment triggers, event claim, message creation, inbox delivery and retry](docs/screenshots/n8n-assignment.png)](docs/screenshots/n8n-assignment.png)

**Reminders and escalation** checks hourly, reminds after 24 hours, and escalates after 72 hours. [Workflow JSON](workflows/overdue-reminders.json)

[![n8n editor showing overdue checks, reminder and escalation routing, inbox delivery and retry](docs/screenshots/n8n-overdue.png)](docs/screenshots/n8n-overdue.png)

## Power BI

**Operations** shows invoice backlog, open findings by owner, and first-pass match rate.

[![Power BI Desktop Operations page with 10 invoices, 7 awaiting review, and 9 findings](docs/screenshots/powerbi-operations.jpg)](docs/screenshots/powerbi-operations.jpg)

**Supplier Performance** compares invoice volume, exception workload, and match rate across suppliers.

[![Power BI Desktop Supplier Performance page with 5 suppliers and 7 exception lines](docs/screenshots/powerbi-suppliers.jpg)](docs/screenshots/powerbi-suppliers.jpg)

[Open the Power BI setup guide](powerbi/README.md) · [See the invoice review screen](docs/screenshots/invoice-evidence.png)

## Run locally

```powershell
./scripts/init-local.ps1
docker compose up --build -d
python scripts/seed-demo.py
```

Open the review workspace at `http://127.0.0.1:8792`. Follow the [n8n setup guide](docs/automation-setup.md) to import the two workflows. Power BI opens with an embedded synthetic snapshot. The [verification notes](docs/VERIFICATION.md) list the scenarios exercised and their results.
