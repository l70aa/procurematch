# Power BI report

Open `Invoice Match Desk.pbip` in Power BI Desktop. The report contains two decision pages: **Operations** and **Supplier Performance**. It imports the SQL views `operations_reporting`, `supplier_performance`, and `match_evidence`, plus `invoice_findings` for resolution-time analysis.

## Open the demo

The `pDataMode` parameter defaults to `Snapshot`. Refresh the PBIP in Desktop to load the synthetic PostgreSQL snapshot embedded in the model. It includes 10 invoice revisions, 9 findings, and 5 supplier-currency groups. Snapshot refresh requires no database credentials. To regenerate it from a clean synthetic seed, set `DATABASE_URL` and run `python powerbi/embed_demo.py`.

## Local connection

Set `pDataMode` to `PostgreSQL` for a live database refresh. The editable Power Query parameters `pServer` and `pDatabase` default to the verified local seed at `127.0.0.1:55439`, database `procurematch`. Start the project database/API, then open the PBIP. On first refresh, sign in through Power BI Desktop's PostgreSQL credential dialog using the local database role configured by the project. Credentials are stored only in local Desktop settings, never in this folder. Use Import mode and refresh after loading or reconciling invoices. For the Compose defaults, change `pServer` to `127.0.0.1:55440` and `pDatabase` to `invoice_match` in Power Query Manage Parameters.

## Pages and definitions

- **Operations:** distinct invoice revisions, pending review backlog, open findings, weighted first-pass line match rate, and average elapsed days for findings with `status = resolved` and a recorded `resolved_at`. Trend and backlog charts follow date and currency filters.
- **Supplier Performance:** supplier/currency comparison by exception lines, line match rate, volume, duplicate flags, and reconciliation outcome mix. The bubble chart helps separate high-volume suppliers from low-volume outliers.
- `Operations` is invoice/revision grain; `Match Evidence` and `Finding Detail` are invoice-line/finding grain; `Supplier Performance` is supplier-currency grain. `Dim Supplier Currency` filters the views. Amounts stay in integer cents in the model; amount measures return blank unless one currency is selected.
- `Current Line Match Rate` is descriptive, not a supplier score or contractual KPI. `First-pass Line Match Rate` is weighted by first-pass line counts. `Average Finding Resolution Days` is calculated only from resolved findings and is not the same as invoice approval lead time. The demo dataset is synthetic and small; do not use it as a live AP control report.
