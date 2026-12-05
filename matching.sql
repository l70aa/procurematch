CREATE OR REPLACE VIEW invoice_documents AS
SELECT h.*,
       ROW_NUMBER() OVER (
           PARTITION BY lower(h.supplier), lower(h.invoice_no), h.revision
           ORDER BY h.imported_at, h.invoice_id
       ) AS occurrence
FROM invoice_headers h;

CREATE OR REPLACE VIEW match_evidence AS
WITH evidence AS (
    SELECT i.invoice_id, i.document_id, i.revision, i.line_no,
           h.supplier, h.invoice_no, h.invoice_date, h.currency, h.owner, h.status,
           h.imported_at, h.occurrence,
           i.po_ref, i.po_line, i.quantity, i.unit_cents,
           SUM(i.quantity) OVER (PARTITION BY i.invoice_id, i.po_ref, i.po_line) AS invoice_po_qty,
           p.supplier AS po_supplier,
           p.quantity AS ordered_qty,
           p.unit_cents AS ordered_unit_cents,
           p.currency AS po_currency,
           COALESCE((SELECT SUM(r.quantity) FROM receipts r
                     WHERE r.po_ref = i.po_ref AND r.po_line = i.po_line
                       AND r.received_on <= CURRENT_DATE), 0) AS received_qty,
           COALESCE((SELECT SUM(prior.quantity) FROM invoice_lines prior
                     JOIN invoice_headers prior_header ON prior_header.invoice_id = prior.invoice_id
                     WHERE prior.po_ref = i.po_ref AND prior.po_line = i.po_line
                       AND lower(prior_header.supplier) = lower(h.supplier)
                       AND prior_header.document_id <> h.document_id
                       AND prior_header.status = 'approved'
                       ), 0) AS previously_billed_qty
    FROM invoice_lines i
    JOIN invoice_documents h ON h.invoice_id = i.invoice_id
    LEFT JOIN purchase_orders p ON p.po_ref = i.po_ref AND p.po_line = i.po_line
), flags AS (
    SELECT *,
       occurrence > 1 AS is_duplicate,
       po_supplier IS NULL AS is_missing_po,
       po_supplier IS NOT NULL AND lower(po_supplier) <> lower(supplier) AS is_supplier_mismatch,
       po_supplier IS NOT NULL AND currency <> po_currency AS is_currency_mismatch,
       po_supplier IS NOT NULL AND invoice_po_qty + previously_billed_qty > ordered_qty AS is_order_exceeded,
       po_supplier IS NOT NULL AND invoice_po_qty > received_qty AS is_receipt_shortfall,
       po_supplier IS NOT NULL AND lower(po_supplier) = lower(supplier)
           AND currency = po_currency AND unit_cents <> ordered_unit_cents AS is_price_mismatch
    FROM evidence
)
SELECT *,
       quantity * unit_cents AS invoice_cents,
       CASE WHEN NOT (is_missing_po OR is_supplier_mismatch OR is_currency_mismatch)
            THEN quantity * (unit_cents - ordered_unit_cents)
       END AS price_variance_cents,
       (is_duplicate OR is_missing_po OR is_supplier_mismatch OR is_currency_mismatch
        OR is_order_exceeded OR is_receipt_shortfall OR is_price_mismatch) AS has_exception,
       CASE WHEN is_duplicate THEN 'Duplicate invoice'
            WHEN is_missing_po THEN 'Missing PO line'
            WHEN is_supplier_mismatch THEN 'Supplier mismatch'
            WHEN is_currency_mismatch THEN 'Currency mismatch'
            WHEN is_order_exceeded THEN 'Exceeds order'
            WHEN is_receipt_shortfall THEN 'Receipt shortfall'
            WHEN is_price_mismatch THEN 'Unit price mismatch'
            ELSE 'Matched'
       END AS outcome,
       CASE WHEN is_duplicate THEN 0.20
            WHEN is_missing_po THEN 0.35
            WHEN is_supplier_mismatch THEN 0.45
            WHEN is_currency_mismatch THEN 0.40
            WHEN is_order_exceeded THEN 0.55
            WHEN is_receipt_shortfall THEN 0.60
            WHEN is_price_mismatch THEN 0.72
            ELSE 1.00
       END::NUMERIC(4,2) AS confidence
FROM flags;

CREATE OR REPLACE VIEW supplier_performance AS
SELECT supplier,
       currency,
       COUNT(DISTINCT invoice_id) AS invoice_count,
       COUNT(*) AS line_count,
       COUNT(*) FILTER (WHERE NOT has_exception) AS matched_lines,
       COUNT(*) FILTER (WHERE has_exception) AS exception_lines,
       COUNT(*) FILTER (WHERE is_duplicate) AS duplicate_invoice_lines,
       SUM(invoice_cents) AS invoice_cents,
       SUM(price_variance_cents) AS price_variance_cents,
       COALESCE(COUNT(*) FILTER (WHERE NOT has_exception)::NUMERIC / NULLIF(COUNT(*), 0), 0) AS match_rate
FROM match_evidence
WHERE status <> 'superseded'
GROUP BY supplier, currency;

CREATE OR REPLACE VIEW operations_reporting AS
WITH line_totals AS (
    SELECT invoice_id, SUM(quantity * unit_cents) AS invoice_cents,
           COUNT(*) AS line_count
    FROM invoice_lines GROUP BY invoice_id
), finding_totals AS (
    SELECT invoice_id,
           COUNT(*) FILTER (WHERE status = 'open') AS open_findings,
           COUNT(*) FILTER (WHERE status = 'resolved') AS resolved_findings,
           COUNT(*) FILTER (WHERE status = 'overridden') AS overridden_findings,
           COUNT(*) FILTER (WHERE status = 'superseded') AS superseded_findings,
           ARRAY_REMOVE(ARRAY_AGG(DISTINCT owner), NULL) AS finding_owners,
           ARRAY_REMOVE(ARRAY_AGG(DISTINCT reason), NULL) AS finding_reasons,
           MAX(resolved_at) AS latest_finding_resolution_at
    FROM invoice_findings GROUP BY invoice_id
)
SELECT h.invoice_id, h.document_id, h.revision, h.supplier, h.invoice_no,
       h.invoice_date, h.currency, h.status, h.owner,
       h.imported_at, h.status_changed_at,
       h.first_pass_outcome, h.first_pass_line_count, h.first_pass_matched_lines,
       COALESCE(lt.invoice_cents, 0) AS invoice_cents,
       COALESCE(lt.line_count, 0) AS line_count,
       COALESCE(ft.open_findings, 0) AS open_findings,
       COALESCE(ft.resolved_findings, 0) AS resolved_findings,
       COALESCE(ft.overridden_findings, 0) AS overridden_findings,
       COALESCE(ft.superseded_findings, 0) AS superseded_findings,
       COALESCE(ft.finding_owners, ARRAY[]::TEXT[]) AS finding_owners,
       COALESCE(ft.finding_reasons, ARRAY[]::TEXT[]) AS finding_reasons,
       ft.latest_finding_resolution_at
FROM invoice_headers h
LEFT JOIN line_totals lt ON lt.invoice_id = h.invoice_id
LEFT JOIN finding_totals ft ON ft.invoice_id = h.invoice_id;
