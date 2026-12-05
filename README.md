# ProcureMatch

A three-way invoice review workspace for accounts payable, purchasing and receiving teams. Compare what a supplier billed with what the business ordered and what the warehouse recorded. Open the actual records behind each exception and follow the invoice through correction and approval.

[Watch the narrated demo](docs/procurematch-demo.mp4) · [Explore the n8n workflows](#automation-in-n8n) · [Run locally](#run-the-demo) · [Open the Power BI report](powerbi/README.md)

## The $5,200 invoice

A purchase order authorizes **100 units at USD 50**. The warehouse receives **80 units**. The supplier bills **100 units at USD 52**, a face value of **USD 5,200**. Two independent questions need an answer.

| Question | Initial evidence | What clears it |
| --- | --- | --- |
| Are all billed units on hand? | 20 units remain outstanding. | Import the second warehouse receipt for 20 units. |
| Does the price match the order? | USD 2 per unit over the agreed price, or USD 200 across the invoice. | Import the supplier's corrected revision at USD 50. |

The corrected invoice totals **USD 5,000**. A finance reviewer can approve it once the balance is rechecked. The original revision remains evidence. The USD 200 is a price difference. A claim of realized savings would require evidence about what the business would otherwise have paid.

[Watch the narrated demo](docs/procurematch-demo.mp4)

![Invoice evidence showing independent quantity and price findings](docs/screenshots/invoice-evidence.png)

## Architecture

```mermaid
flowchart LR
  PO[Purchase orders] --> API[Python CSV intake]
  GR[Goods receipts] --> API
  IV[Supplier invoices] --> API
  API --> PG[(PostgreSQL)]
  PG --> RULE[SQL matching rules]
  RULE --> F[Line-level findings]
  F --> Q[Review workspace]
  F --> W[n8n assignment and escalation]
  W --> I[Local team inbox]
  Q --> A[Decision and revision history]
  A --> X[Approved invoice export]
  PG --> B[Power BI management report]
```

## Automation in n8n

### Assign new findings

When SQL flags an invoice line, the workflow claims the event and delivers it to the team's local inbox. A failed delivery enters the retry queue.

[![n8n assignment workflow with manual and scheduled triggers, event claim, inbox delivery, and retry path](docs/screenshots/finding-assignment-map.svg)](docs/screenshots/finding-assignment-map.svg)

[Import the assignment workflow](workflows/finding-assignment.json)

### Remind and escalate

The hourly workflow follows up on findings that are still open. It reminds the owner after 24 hours and escalates after 72 hours.

[![n8n overdue workflow showing the hourly check, event claim, inbox delivery, and retry path](docs/screenshots/overdue-reminders-map.svg)](docs/screenshots/overdue-reminders-map.svg)

[Import the reminder and escalation workflow](workflows/overdue-reminders.json) · [Open the n8n setup guide](docs/automation-setup.md)

The maps show the nodes and connections from the exported workflows. The screenshot below shows their delivered assignments, reminders, and escalations in the application.

![Local team inbox with assignment, overdue, and escalation messages](docs/screenshots/team-inbox.png)

<details>
<summary>See the review queue and approved invoice</summary>

![Review queue with invoice filters and exception counts](docs/screenshots/review-queue.png)

![Approved invoice with a corrected face value of USD 5,000](docs/screenshots/approved-invoice.png)

</details>

## Run the demo

Use Docker Compose for PostgreSQL, the review app, and n8n. From PowerShell in the project directory, run:

```powershell
./scripts/init-local.ps1
docker compose up --build -d
python scripts/seed-demo.py
```

Open the review workspace at `http://127.0.0.1:8792`. Use the reviewer key from your local `.env` when recording a decision. See [Local automation setup](docs/automation-setup.md) for n8n imports and [Verification](docs/VERIFICATION.md) for the SQL, HTTP, and browser checks.

For a native Python run, install `requirements.txt`, set `DATABASE_URL` to a dedicated PostgreSQL database, set `REVIEWER_API_KEY` and `WORKFLOW_API_KEY` to local secrets, and run `./scripts/start-local.ps1`. Seed the base CSVs with the same command above.

## Reading the workspace

- **Review queue.** Find a document by invoice number or supplier. Filter by status, owner, reason, age in days, or minimum invoice face value. Age here is measured from the invoice date.
- **Document comparison.** Read the order, receipt, and supplier values side by side. An invoice can have several findings. Follow each finding and the decision history before approving, rejecting, or overriding.
- **Imports.** Choose the source type, inspect the sample header, upload a CSV, and read the batch result. Source money fields use integer cents. Synthetic demo amounts assume two decimal places.
- **Team inbox.** Inspect deliveries created by the local workflows. No real supplier emails are required.
- **Approved CSV.** Download approved invoice records for a downstream accounting-system handoff.

## Data and workflow definitions

| Record | Grain | Why it matters |
| --- | --- | --- |
| Purchase order | One authorized order line | Defines supplier, quantity, currency and agreed unit price. |
| Receipt | One posted receipt against an order line | Partial shipments build the received balance. |
| Invoice revision | One version of a source document | Corrections remain traceable to earlier submissions. |
| Invoice line | One billed line within a revision | Matching uses the line's order reference, units and price. |
| Finding | One failed rule on a specific invoice line | Two discrepancies on one line can be resolved independently. |
| Decision | One dated reviewer or system action | Records who acted and why. |
| Workflow delivery | One idempotent assignment or reminder | Replaying a job must not create a second copy of the same notice. |

**Reporting grains.** Count held face value once per current invoice within each currency. Count findings at rule level. A unit shortfall is measured in units and a price variance in currency. First-pass match measures the outcome at intake, while current status reflects later evidence.

All examples are synthetic. Use the included environment with demo records and local reviewer credentials. Payment execution, OCR and live ERP writeback are outside this release.

## Management report

The two-page Power BI project tracks backlog, ownership, supplier discrepancies, and finding resolution time. [Open the Power BI setup guide](powerbi/README.md).

## References

The product and its fixtures were developed for this portfolio. Microsoft documents the accounts-payable context for three-way invoice matching. HexProcure was reviewed as a public example of procurement software. [Microsoft Dynamics 365 Finance](https://learn.microsoft.com/dynamics365/finance/accounts-payable/auto-vendr-invc-process) · [HexProcure](https://github.com/maticijus/hexprocure)
