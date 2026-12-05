# Demo cases

| Invoice | Scenario |
| --- | --- |
| MC-5200 | Two simultaneous discrepancies. Use the second receipt and corrected invoice files in sequence. |
| AO-053 | Multiple lines on one invoice plus a separate document reusing the invoice number. |
| DC-055 | Partial warehouse receipt. |
| CL-017 | Unit price variance. |
| AO-056 | Billed quantity over the PO balance. |
| AO-057 | Missing order reference. |
| DC-056 | Supplier differs from the purchase order. |

For MC-5200, start with the three base CSVs. Import `data/second_receipt.csv` as Goods receipts. Then import `data/corrected_invoice.csv` as Supplier invoice lines. Expected face values are USD 5,200 for revision one and USD 5,000 for revision two.
