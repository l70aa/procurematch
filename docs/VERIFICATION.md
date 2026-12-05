# Verification

Run the following checks from the repository directory.

## PostgreSQL reconciliation

Use a disposable PostgreSQL database. Apply the schema and matching views, then run the transactional test.

```powershell
psql -v ON_ERROR_STOP=1 -d procurematch_test -f schema.sql -f matching.sql -f tests/flagship.sql
```

The test uses synthetic records and rolls back its data. It checks that the USD 5,200 invoice starts with a shortage and a USD 200 price difference, that a receipt dated after the invoice clears the shortage, and that the operations view counts face value once when two findings exist.

## HTTP and browser checks

Start the app on a separate test database. Set `PM_TEST_URL` to its base URL and `REVIEWER_API_KEY` to the test review key. Then run `python -m unittest discover -s tests -v`. The HTTP suite inserts uniquely identified synthetic records.

For browser captures, install Playwright and its Chromium browser, seed the base CSV files, and run `python scripts/verify-browser.py --url http://127.0.0.1:8792/`. This verifies queue filtering and invoice navigation before saving the queue and evidence screenshots.

## Recorded local run

The browser walkthrough completed against a disposable PostgreSQL database. It loaded MC-5200, posted the remaining receipt, imported the corrected invoice, recorded reviewer approval and verified the approved CSV. The screenshots and narrated video are linked from the project README.

An isolated n8n instance ran both workflow definitions against the live API. PostgreSQL recorded 13 assignment deliveries, one overdue reminder and one escalation. The overdue and escalation cases used artificially aged synthetic findings. See [the local inbox capture](screenshots/team-inbox.png).

The clean-database acceptance run passed all 11 Python tests. It covered atomic import validation, duplicate file replay, independent findings, superseded revisions, explicit approval after an override, a concurrent approval conflict, inbox idempotency, and delivery retry.

## Power BI reconciliation baseline

The base seed, before importing the flagship correction, has 10 invoice revisions, 7 pending review, and 9 open findings. Pending face value is USD 17,999.50. The weighted first-pass line match rate is 4 of 11 lines (36.36%). These are PostgreSQL reference results for an unfiltered report with USD selected.

Meridian Components has one invoice line, one exception line and two findings. The line-level supplier chart and finding-level operations count therefore answer different questions.

After the browser walkthrough on the clean checkout, MC-5200 revision 1 reported USD 5,200 as superseded, with zero open findings and one superseded finding. Revision 2 reported USD 5,000 as approved, with zero open findings. The pending balance should exclude both revisions after approval.

Power BI Desktop successfully refreshed the embedded PostgreSQL snapshot and rendered both pages. Operations showed 10 invoices, 7 awaiting review, 9 open findings, and 36.4% first-pass match after rounding. Supplier Performance showed 5 suppliers, 7 exception lines, and 1 duplicate invoice line. These figures reconcile to the seed. The resolution-duration card was blank because the snapshot contains no resolved findings. Live PostgreSQL credential refresh and the full Docker Compose launch were not verified on this host.

Desktop cross-filtering also passed. Selecting Atlas Office changed Supplier Performance from five suppliers to one, the current line match rate from 36.4% to 50.0%, and exception lines from seven to three. Clearing the selection restored the original values.
