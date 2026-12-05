# Interview walkthrough

Use the synthetic flagship invoice in a fresh demo database. The walkthrough is designed for an accounts-payable analyst or hiring manager.

1. **Open the review queue.** Select the flagship supplier invoice for USD 5,200. Show the owner and reason filters. Explain that face value and discrepancy amounts answer different questions.
2. **Inspect the documents.** Point to the purchase order for 100 units at USD 50, the warehouse receipt for 80 units, and the invoice for 100 units at USD 52. Show the two independent findings and their assigned teams.
3. **Record the delivery.** In the import workspace, upload the second receipt for 20 units. Reopen the invoice. The warehouse issue clears. The price difference of USD 200 remains.
4. **Review the correction.** Import revision two at USD 50 per unit. Open the corrected document, enter the reviewer key, and approve with the reason “Delivery complete and revised unit price agrees with the purchase order.”
5. **Show the evidence.** Inspect decision history, the approved CSV and the management report. Refresh the Power BI model after the decision. Verify the amount, revision and currency against SQL.

**Interview question to invite:** “What happens if a second reviewer approves another invoice against those same units?” Demonstrate the competing-invoice test and explain the transaction boundary.
