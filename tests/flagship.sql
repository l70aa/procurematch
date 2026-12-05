BEGIN;
INSERT INTO purchase_orders (po_ref, po_line, supplier, quantity, unit_cents)
VALUES ('QA-PO-200', 1, 'Meridian Components', 100, 5000);
INSERT INTO receipts (receipt_id, po_ref, po_line, received_on, quantity)
VALUES ('QA-GR-A', 'QA-PO-200', 1, CURRENT_DATE - 3, 80);
INSERT INTO invoice_headers (invoice_id, document_id, supplier, invoice_no, invoice_date)
VALUES ('QA-PM-200', 'QA-PM-200', 'Meridian Components', 'QA-MC-5200', CURRENT_DATE - 2);
INSERT INTO invoice_lines (invoice_id, document_id, revision, line_no, po_ref, po_line, quantity, unit_cents)
VALUES ('QA-PM-200', 'QA-PM-200', 1, 1, 'QA-PO-200', 1, 100, 5200);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM match_evidence WHERE invoice_id = 'QA-PM-200'
                   AND is_receipt_shortfall AND is_price_mismatch
                   AND invoice_cents = 520000 AND price_variance_cents = 20000) THEN
        RAISE EXCEPTION 'Expected both findings on the initial USD 5,200 invoice';
    END IF;
END
$$;
INSERT INTO receipts (receipt_id, po_ref, po_line, received_on, quantity)
VALUES ('QA-GR-B', 'QA-PO-200', 1, CURRENT_DATE - 1, 20);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM match_evidence WHERE invoice_id = 'QA-PM-200'
                   AND NOT is_receipt_shortfall AND is_price_mismatch) THEN
        RAISE EXCEPTION 'Expected the second receipt to clear the quantity finding only';
    END IF;
END
$$;
INSERT INTO invoice_findings (finding_id, invoice_id, line_no, reason, owner)
VALUES ('QA-F-1', 'QA-PM-200', 1, 'Receipt shortfall', 'Warehouse'),
       ('QA-F-2', 'QA-PM-200', 1, 'Unit price mismatch', 'Purchasing');
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM operations_reporting WHERE invoice_id = 'QA-PM-200'
                   AND invoice_cents = 520000 AND line_count = 1 AND open_findings = 2) THEN
        RAISE EXCEPTION 'Expected one invoice face value and two independent findings';
    END IF;
END
$$;
UPDATE invoice_headers SET currency = 'EUR' WHERE invoice_id = 'QA-PM-200';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM match_evidence WHERE invoice_id = 'QA-PM-200'
                   AND is_currency_mismatch AND NOT is_price_mismatch
                   AND price_variance_cents IS NULL) THEN
        RAISE EXCEPTION 'Expected a currency blocker and no cross-currency price variance';
    END IF;
END
$$;
ROLLBACK;
