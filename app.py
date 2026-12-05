"""Invoice Match Desk API and local PostgreSQL persistence."""
from __future__ import annotations

import csv
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
from typing import Any

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATABASE_URL = os.getenv("DATABASE_URL", "")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
MAX_CSV_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 20_000
REVIEWER_API_KEY = os.getenv("REVIEWER_API_KEY") or ("demo-review-key" if ENVIRONMENT != "production" else "")
WORKFLOW_API_KEY = os.getenv("WORKFLOW_API_KEY") or REVIEWER_API_KEY

PO_COLUMNS = {"po_ref", "po_line", "supplier", "quantity", "unit_cents"}
RECEIPT_COLUMNS = {"receipt_id", "po_ref", "po_line", "received_on", "quantity"}
INVOICE_COLUMNS = {
    "document_id", "supplier", "invoice_no", "invoice_date", "line_no",
    "po_ref", "po_line", "quantity", "unit_cents",
}
INVOICE_OPTIONAL = {"currency", "revision", "owner"}
DATASETS = {"purchase_orders", "receipts", "invoice_lines"}
ASSETS = {"index.html", "ui.js", "ui.css"}
MAX_REASON_LENGTH = 1000


class DecisionBody(BaseModel):
    reason: str = ""
    finding_id: str | None = None


class AssignBody(BaseModel):
    owner: str = Field(min_length=1, max_length=120)
    finding_id: str | None = None
    reason: str = "Assignment updated"


class ClaimBody(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    limit: int = Field(default=20, ge=1, le=100)
    event_types: list[str] | None = None


class AckBody(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    outcome: str = "simulated"


class RetryBody(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    error: str = Field(min_length=1, max_length=1000)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    if os.getenv("SEED_DEMO", "true").lower() not in {"0", "false", "no"}:
        seed_if_empty()
    yield


app = FastAPI(title="Invoice Match Desk API", version="1.0.0", lifespan=lifespan)


def db_connect():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL must point to the local PostgreSQL database.")
    return psycopg.connect(DATABASE_URL, connect_timeout=5, row_factory=dict_row)


def initialize_database() -> None:
    with db_connect() as conn:
        conn.execute((ROOT / "schema.sql").read_text(encoding="utf-8"), prepare=False)
        expected = {
            "invoice_documents": ["invoice_id", "document_id", "revision", "supplier", "invoice_no", "invoice_date", "currency", "owner", "status", "imported_at", "status_changed_at", "first_pass_outcome", "first_pass_line_count", "first_pass_matched_lines", "occurrence"],
            "match_evidence": ["invoice_id", "document_id", "revision", "line_no", "supplier", "invoice_no", "invoice_date", "currency", "owner", "status", "imported_at", "occurrence", "po_ref", "po_line", "quantity", "unit_cents", "invoice_po_qty", "po_supplier", "ordered_qty", "ordered_unit_cents", "po_currency", "received_qty", "previously_billed_qty", "is_duplicate", "is_missing_po", "is_supplier_mismatch", "is_currency_mismatch", "is_order_exceeded", "is_receipt_shortfall", "is_price_mismatch", "invoice_cents", "price_variance_cents", "has_exception", "outcome", "confidence"],
            "supplier_performance": ["supplier", "currency", "invoice_count", "line_count", "matched_lines", "exception_lines", "duplicate_invoice_lines", "invoice_cents", "price_variance_cents", "match_rate"],
            "operations_reporting": ["invoice_id", "document_id", "revision", "supplier", "invoice_no", "invoice_date", "currency", "status", "owner", "imported_at", "status_changed_at", "first_pass_outcome", "first_pass_line_count", "first_pass_matched_lines", "invoice_cents", "line_count", "open_findings", "resolved_findings", "overridden_findings", "superseded_findings", "finding_owners", "finding_reasons", "latest_finding_resolution_at"],
        }
        actual = {}
        for name in expected:
            actual[name] = [r["column_name"] for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position",
                (name,),
            ).fetchall()]
        if any(actual[name] != columns for name, columns in expected.items()):
            # Rebuild only when a view contract changed. No CASCADE: preserve unrelated dependent views.
            for name in ("operations_reporting", "supplier_performance", "match_evidence", "invoice_documents"):
                conn.execute(f"DROP VIEW IF EXISTS {name}")
        conn.execute((ROOT / "matching.sql").read_text(encoding="utf-8"), prepare=False)


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _read_csv(text: str, required: set[str], optional: set[str] = frozenset()) -> list[dict[str, str]]:
    try:
        stream = io.StringIO(text.lstrip("\ufeff"), newline="")
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames
        if not headers or any(not h for h in headers) or len(set(headers)) != len(headers):
            raise ValueError("CSV must have one unique, non-empty header row.")
        header_set = set(headers)
        if not required.issubset(header_set) or not header_set.issubset(required | optional):
            raise ValueError("Expected CSV columns: " + ", ".join(sorted(required)))
        rows: list[dict[str, str]] = []
        for row in reader:
            if len(rows) >= MAX_CSV_ROWS:
                raise ValueError(f"CSV may contain at most {MAX_CSV_ROWS} data rows.")
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Malformed CSV record at line {reader.line_num}.")
            cleaned = {key: (value or "").strip() for key, value in row.items()}
            if any(not cleaned.get(key) for key in required):
                raise ValueError(f"Empty value at CSV line {reader.line_num}.")
            rows.append(cleaned)
        if not rows:
            raise ValueError("CSV contains no data rows.")
        return rows
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV: {exc}") from exc


def _integer(value: str, name: str, *, minimum: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a whole number.") from exc
    if number < minimum or number > 100_000_000:
        raise ValueError(f"{name} must be between {minimum} and 100000000.")
    return number


def _iso_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must use YYYY-MM-DD format.") from exc


def _currency(value: str) -> str:
    result = value.upper()
    if not re.fullmatch(r"[A-Z]{3}", result):
        raise ValueError("currency must be a 3-letter ISO-style code.")
    return result


def _owner_for(reason: str) -> str:
    if reason == "Receipt shortfall":
        return "Warehouse"
    if reason in {"Unit price mismatch", "Currency mismatch"}:
        return "Finance"
    return "Purchasing"


def _finding_reason(row: dict[str, Any]) -> list[str]:
    reasons = []
    for field, label in (
        ("is_duplicate", "Duplicate invoice"),
        ("is_missing_po", "Missing PO line"),
        ("is_supplier_mismatch", "Supplier mismatch"),
        ("is_currency_mismatch", "Currency mismatch"),
        ("is_order_exceeded", "Exceeds order"),
        ("is_receipt_shortfall", "Receipt shortfall"),
        ("is_price_mismatch", "Unit price mismatch"),
    ):
        if row.get(field):
            reasons.append(label)
    return reasons


def _enqueue_new_finding(conn, finding: dict[str, Any], invoice: dict[str, Any]) -> None:
    due_at = datetime.now(timezone.utc) + timedelta(hours=24)
    payload = {
        "invoice_id": invoice["invoice_id"], "document_id": invoice["document_id"],
        "revision": invoice["revision"], "invoice_no": invoice["invoice_no"],
        "supplier": invoice["supplier"], "line_no": finding["line_no"],
        "finding_id": finding["finding_id"], "reason": finding["reason"],
        "owner": finding["owner"], "first_seen_at": finding["first_seen_at"].isoformat(),
        "due_at": due_at.isoformat(), "age_hours": 0,
        "recommended_action": _recommended_action(finding["reason"]),
        "subject": f"Review {finding['reason'].lower()} — {invoice['invoice_no']}",
        "body": f"{invoice['supplier']} invoice {invoice['invoice_no']}, line {finding['line_no']}: {finding['reason']}. Assigned queue: {finding['owner']}. Please review in Invoice Match Desk.",
    }
    key = f"finding:{finding['finding_id']}:created:{finding['first_seen_at'].isoformat()}"
    conn.execute(
        "INSERT INTO workflow_outbox(event_type,idempotency_key,payload) VALUES ('finding.created',%s,%s::jsonb) ON CONFLICT (idempotency_key) DO NOTHING",
        (key, json.dumps(payload)),
    )


def _recommended_action(reason: str) -> str:
    return {
        "Receipt shortfall": "Confirm remaining units with the warehouse and compare the receipt date to the invoice date.",
        "Unit price mismatch": "Check the contracted PO rate and ask Finance to confirm the variance before approval.",
        "Currency mismatch": "Confirm the PO and invoice currency before converting or approving the amount.",
        "Missing PO line": "Ask Purchasing to verify the PO reference and line number.",
        "Supplier mismatch": "Verify supplier identity against the PO and vendor master.",
        "Exceeds order": "Compare cumulative approved billing with the ordered quantity.",
        "Duplicate invoice": "Compare supplier, invoice number, and revision before processing.",
    }.get(reason, "Review the evidence and document the resolution.")


def _store_findings(conn, invoice_id: str) -> None:
    invoice = conn.execute("SELECT * FROM invoice_headers WHERE invoice_id=%s", (invoice_id,)).fetchone()
    if invoice["status"] == "superseded":
        return
    evidence = conn.execute("SELECT * FROM match_evidence WHERE invoice_id=%s ORDER BY line_no", (invoice_id,)).fetchall()
    matched = 0
    expected: dict[tuple[int, str], tuple[str, int]] = {}
    for row in evidence:
        reasons = _finding_reason(row)
        if not reasons:
            matched += 1
        for reason in reasons:
            owner = _owner_for(reason)
            finding_id = f"{invoice_id}:L{row['line_no']}:{reason.lower().replace(' ', '-') }"
            amount = 0
            if reason == "Unit price mismatch":
                amount = int(row["price_variance_cents"] or 0)
            elif reason == "Receipt shortfall":
                amount = max(0, int(row["invoice_po_qty"]) - int(row["received_qty"])) * int(row["unit_cents"])
            elif reason == "Exceeds order":
                amount = max(0, int(row["invoice_po_qty"]) + int(row["previously_billed_qty"]) - int(row["ordered_qty"])) * int(row["unit_cents"])
            elif reason in {"Currency mismatch", "Supplier mismatch", "Missing PO line", "Duplicate invoice"}:
                amount = int(row["invoice_cents"])
            expected[(row["line_no"], reason)] = (owner, amount)

    existing = conn.execute("SELECT * FROM invoice_findings WHERE invoice_id=%s AND status='open'", (invoice_id,)).fetchall()
    for old in existing:
        key = (old["line_no"], old["reason"])
        if key not in expected:
            conn.execute("UPDATE invoice_findings SET status='resolved',resolved_at=now() WHERE finding_id=%s", (old["finding_id"],))
            conn.execute("""INSERT INTO invoice_actions(invoice_id,action,reviewer,reason,finding_id)
                VALUES (%s,'system_resolve','System','Updated evidence no longer supports this finding.',%s)""",
                (invoice_id, old["finding_id"]))

    for (line_no, reason), (owner, amount) in expected.items():
        finding_id = f"{invoice_id}:L{line_no}:{reason.lower().replace(' ', '-') }"
        active = conn.execute("SELECT * FROM invoice_findings WHERE finding_id=%s", (finding_id,)).fetchone()
        if active:
            if active["status"] == "open":
                conn.execute("UPDATE invoice_findings SET amount_cents=%s WHERE finding_id=%s", (amount, finding_id))
            elif active["status"] == "overridden" and int(active["amount_cents"]) == amount:
                # A reviewer accepted this exact variance; do not reopen it during an approval recheck.
                continue
            else:
                conn.execute("UPDATE invoice_findings SET status='open',owner=%s,amount_cents=%s,first_seen_at=now(),resolved_at=NULL WHERE finding_id=%s",
                             (owner, amount, finding_id))
                conn.execute("INSERT INTO invoice_actions(invoice_id,action,reviewer,reason,finding_id,owner) VALUES (%s,'system_reopen','System','The issue reappeared after source evidence changed.',%s,%s)",
                             (invoice_id, finding_id, owner))
                reopened = conn.execute("SELECT * FROM invoice_findings WHERE finding_id=%s", (finding_id,)).fetchone()
                _enqueue_new_finding(conn, reopened, invoice)
            continue
        finding = conn.execute(
            """INSERT INTO invoice_findings(finding_id,invoice_id,line_no,reason,owner,amount_cents)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
            (finding_id, invoice_id, line_no, reason, owner, amount),
        ).fetchone()
        _enqueue_new_finding(conn, finding, invoice)

    open_count = conn.execute("SELECT COUNT(*) AS n FROM invoice_findings WHERE invoice_id=%s AND status='open'", (invoice_id,)).fetchone()["n"]
    if invoice["first_pass_line_count"] == 0:
        status = "pending_review" if open_count else "matched"
        conn.execute("""UPDATE invoice_headers SET status=%s,status_changed_at=now(),first_pass_outcome=%s,
            first_pass_line_count=%s,first_pass_matched_lines=%s WHERE invoice_id=%s""",
            (status, "exception" if open_count else "matched", len(evidence), matched, invoice_id))
    else:
        current = conn.execute("SELECT status FROM invoice_headers WHERE invoice_id=%s", (invoice_id,)).fetchone()["status"]
        if open_count and current in {"matched", "approved", "overridden"}:
            status = "pending_review"
        elif not open_count and current == "pending_review":
            status = "matched"
        else:
            status = current
        conn.execute("UPDATE invoice_headers SET status=%s,status_changed_at=CASE WHEN status<>%s THEN now() ELSE status_changed_at END WHERE invoice_id=%s",
                     (status, status, invoice_id))


def _parse_dataset(dataset: str, text: str):
    if dataset == "purchase_orders":
        rows = _read_csv(text, PO_COLUMNS, {"currency"})
        prepared = []
        seen = set()
        for row in rows:
            po_line = _integer(row["po_line"], "po_line", minimum=1)
            quantity = _integer(row["quantity"], "quantity", minimum=1)
            cents = _integer(row["unit_cents"], "unit_cents")
            key = (row["po_ref"], po_line)
            if key in seen:
                raise ValueError(f"Duplicate PO line {key[0]} / {key[1]} in this CSV.")
            seen.add(key)
            prepared.append((row["po_ref"], po_line, row["supplier"], quantity, cents, _currency(row.get("currency") or "USD")))
        return prepared
    if dataset == "receipts":
        rows = _read_csv(text, RECEIPT_COLUMNS)
        prepared = []
        seen = set()
        for row in rows:
            po_line = _integer(row["po_line"], "po_line", minimum=1)
            quantity = _integer(row["quantity"], "quantity", minimum=1)
            key = row["receipt_id"]
            if key in seen:
                raise ValueError(f"Duplicate receipt_id {key} in this CSV.")
            seen.add(key)
            prepared.append((key, row["po_ref"], po_line, _iso_date(row["received_on"], "received_on"), quantity))
        return prepared
    if dataset == "invoice_lines":
        rows = _read_csv(text, INVOICE_COLUMNS, INVOICE_OPTIONAL)
        grouped: dict[tuple[str, int], dict[str, Any]] = {}
        for row in rows:
            revision = _integer(row.get("revision") or "1", "revision", minimum=1)
            line_no = _integer(row["line_no"], "line_no", minimum=1)
            po_line = _integer(row["po_line"], "po_line", minimum=1)
            quantity = _integer(row["quantity"], "quantity", minimum=1)
            cents = _integer(row["unit_cents"], "unit_cents")
            key = (row["document_id"], revision)
            owner = row.get("owner", "Unassigned") or "Unassigned"
            header = (row["supplier"], row["invoice_no"], _iso_date(row["invoice_date"], "invoice_date"), _currency(row.get("currency") or "USD"), owner)
            item = grouped.setdefault(key, {"header": header, "lines": [], "seen_lines": set()})
            if item["header"] != header:
                raise ValueError(f"Invoice lines disagree on header values for {key[0]} revision {revision}.")
            if line_no in item["seen_lines"]:
                raise ValueError(f"Duplicate invoice line {line_no} for {key[0]} revision {revision}.")
            item["seen_lines"].add(line_no)
            item["lines"].append((line_no, row["po_ref"], po_line, quantity, cents))
        return grouped
    raise ValueError("Unknown dataset. Use purchase_orders, receipts, or invoice_lines.")


def _supersede_older_revisions(conn, document_id: str, current_revision: int) -> None:
    older = conn.execute("SELECT invoice_id,revision FROM invoice_headers WHERE document_id=%s AND revision<%s AND status<>'superseded' FOR UPDATE",
                         (document_id, current_revision)).fetchall()
    for prior in older:
        open_findings = conn.execute("SELECT finding_id FROM invoice_findings WHERE invoice_id=%s AND status='open'", (prior["invoice_id"],)).fetchall()
        conn.execute("UPDATE invoice_headers SET status='superseded',status_changed_at=now() WHERE invoice_id=%s", (prior["invoice_id"],))
        conn.execute("UPDATE invoice_findings SET status='superseded' WHERE invoice_id=%s AND status='open'", (prior["invoice_id"],))
        for finding in open_findings:
            conn.execute("INSERT INTO invoice_actions(invoice_id,action,reviewer,reason,finding_id) VALUES (%s,'system_resolve','System','Superseded by a newer invoice revision.',%s)",
                         (prior["invoice_id"], finding["finding_id"]))
            conn.execute("UPDATE workflow_outbox SET status='dead',last_error='Superseded by a newer invoice revision',claimed_by=NULL,lease_until=NULL WHERE status IN ('ready','claimed') AND payload->>'finding_id'=%s",
                         (finding["finding_id"],))


def import_csv(dataset: str, raw: bytes, filename: str = "", imported_by: str = "system") -> dict[str, Any]:
    if dataset not in DATASETS:
        raise HTTPException(404, "Unknown import dataset.")
    if not raw or len(raw) > MAX_CSV_BYTES:
        raise HTTPException(413, f"CSV must be between 1 byte and {MAX_CSV_BYTES} bytes.")
    try:
        text = raw.decode("utf-8-sig")
        prepared = _parse_dataset(dataset, text)
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "CSV must be UTF-8 encoded.") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    digest = hashlib.sha256(raw).hexdigest()
    affected: list[str] = []
    rows_count = len(prepared)
    try:
        with db_connect() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"{dataset}:{digest}",))
                prior_batch = conn.execute("SELECT import_id,rows_imported FROM import_batches WHERE dataset=%s AND sha256=%s", (dataset, digest)).fetchone()
                if prior_batch:
                    open_count = conn.execute("SELECT COUNT(*) AS n FROM invoice_findings WHERE status='open'").fetchone()["n"]
                    return {"import_id": prior_batch["import_id"], "dataset": dataset,
                            "rows_imported": prior_batch["rows_imported"], "rows_rejected": 0,
                            "idempotent_replay": True,
                            "summary": {"invoices_rechecked": 0, "open_findings": open_count}}
                if dataset == "purchase_orders":
                    conn.cursor().executemany(
                        """INSERT INTO purchase_orders(po_ref,po_line,supplier,quantity,unit_cents,currency)
                           VALUES (%s,%s,%s,%s,%s,%s)
                           ON CONFLICT(po_ref,po_line) DO UPDATE SET supplier=excluded.supplier,
                           quantity=excluded.quantity,unit_cents=excluded.unit_cents,currency=excluded.currency,updated_at=now()""",
                        sorted(prepared, key=lambda row: (row[0], row[1])),
                    )
                elif dataset == "receipts":
                    for po_ref, po_line in sorted({(row[1], row[2]) for row in prepared}):
                        conn.execute("SELECT po_ref FROM purchase_orders WHERE po_ref=%s AND po_line=%s FOR UPDATE", (po_ref, po_line))
                    conn.cursor().executemany(
                        """INSERT INTO receipts(receipt_id,po_ref,po_line,received_on,quantity)
                           VALUES (%s,%s,%s,%s,%s) ON CONFLICT(receipt_id) DO UPDATE SET
                           po_ref=excluded.po_ref,po_line=excluded.po_line,received_on=excluded.received_on,quantity=excluded.quantity""",
                        prepared,
                    )
                    affected = [r["invoice_id"] for r in conn.execute("SELECT DISTINCT invoice_id FROM invoice_lines").fetchall()]
                else:
                    for (document_id, revision), data in prepared.items():
                        latest_revision = conn.execute("SELECT MAX(revision) AS revision FROM invoice_headers WHERE document_id=%s", (document_id,)).fetchone()["revision"]
                        if latest_revision is not None and revision < latest_revision:
                            raise ValueError(f"Cannot import revision {revision} after revision {latest_revision} for {document_id}.")
                        supplier, invoice_no, invoice_date, currency, owner = data["header"]
                        invoice_id = f"{document_id}::r{revision}"
                        prior = conn.execute("SELECT invoice_id FROM invoice_headers WHERE invoice_id=%s", (invoice_id,)).fetchone()
                        if prior:
                            raise ValueError(f"Invoice revision {document_id} r{revision} already exists; use the next revision number for corrected documents.")
                        conn.execute(
                            """INSERT INTO invoice_headers(invoice_id,document_id,revision,supplier,invoice_no,invoice_date,currency,owner,status)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'pending_review')
                               ON CONFLICT(invoice_id) DO UPDATE SET supplier=excluded.supplier,invoice_no=excluded.invoice_no,
                               invoice_date=excluded.invoice_date,currency=excluded.currency,owner=excluded.owner,
                               status='pending_review',status_changed_at=now(),imported_at=now()""",
                            (invoice_id, document_id, revision, supplier, invoice_no, invoice_date, currency, owner),
                        )
                        conn.cursor().executemany(
                            """INSERT INTO invoice_lines(invoice_id,document_id,revision,line_no,po_ref,po_line,quantity,unit_cents)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                            [(invoice_id, document_id, revision, *line) for line in data["lines"]],
                        )
                        _supersede_older_revisions(conn, document_id, revision)
                        affected.append(invoice_id)
                if dataset == "purchase_orders":
                    affected = [r["invoice_id"] for r in conn.execute("SELECT DISTINCT invoice_id FROM invoice_lines").fetchall()]
                for invoice_id in affected:
                    _store_findings(conn, invoice_id)
                conn.execute(
                    "INSERT INTO import_batches(dataset,filename,sha256,rows_imported,imported_by) VALUES (%s,%s,%s,%s,%s)",
                    (dataset, Path(filename).name[:255], digest, rows_count, imported_by[:120]),
                )
                summary = {
                    "invoices_rechecked": len(affected),
                    "open_findings": conn.execute("SELECT COUNT(*) AS n FROM invoice_findings WHERE status='open'").fetchone()["n"],
                }
                batch = conn.execute("SELECT currval(pg_get_serial_sequence('import_batches','import_id')) AS import_id").fetchone()
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except psycopg.IntegrityError as exc:
        detail = str(exc).splitlines()[0]
        raise HTTPException(400, f"Import rejected; no rows were committed. {detail}") from exc
    return {"import_id": batch["import_id"], "dataset": dataset, "rows_imported": rows_count, "rows_rejected": 0, "summary": summary}


def seed_if_empty() -> None:
    with db_connect() as conn:
        if conn.execute("SELECT EXISTS (SELECT 1 FROM purchase_orders)").fetchone()["exists"]:
            return
    for dataset, filename in (("purchase_orders", "purchase_orders.csv"), ("receipts", "receipts.csv"), ("invoice_lines", "invoice_lines.csv")):
        path = DATA_DIR / filename
        if path.exists():
            import_csv(dataset, path.read_bytes(), filename, "demo-seed")


def _reviewer(key: str | None) -> str:
    if not REVIEWER_API_KEY or not key or not hmac.compare_digest(REVIEWER_API_KEY, key):
        raise HTTPException(401, "Valid X-Reviewer-Key header required.")
    return "Demo Reviewer" if ENVIRONMENT != "production" else "Reviewer"


def _workflow(key: str | None) -> str:
    if not WORKFLOW_API_KEY or not key or not hmac.compare_digest(WORKFLOW_API_KEY, key):
        raise HTTPException(401, "Valid X-Workflow-Key header required.")
    return "n8n"


def _invoice_summaries(*, owner: str | None = None, status: str | None = None,
                       reason: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    clauses = []
    params: list[Any] = []
    if owner:
        clauses.append("EXISTS (SELECT 1 FROM invoice_findings f WHERE f.invoice_id=h.invoice_id AND f.status='open' AND f.owner=%s)")
        params.append(owner)
    if status:
        clauses.append("h.status=%s")
        params.append(status)
    if reason:
        clauses.append("EXISTS (SELECT 1 FROM invoice_findings f WHERE f.invoice_id=h.invoice_id AND f.status='open' AND f.reason=%s)")
        params.append(reason)
    if q:
        clauses.append("(h.document_id ILIKE %s OR h.invoice_no ILIKE %s OR h.supplier ILIKE %s)")
        params.extend([f"%{q}%"] * 3)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"""WITH totals AS (
          SELECT invoice_id,SUM(quantity*unit_cents)::BIGINT AS total_cents FROM invoice_lines GROUP BY invoice_id
        ), finding_rollup AS (
          SELECT invoice_id,COUNT(*) FILTER (WHERE status='open')::INTEGER AS findings_count,
                 ARRAY_REMOVE(ARRAY_AGG(DISTINCT reason) FILTER (WHERE status='open'),NULL) AS reasons,
                 ARRAY_REMOVE(ARRAY_AGG(DISTINCT owner) FILTER (WHERE status='open'),NULL) AS owners
          FROM invoice_findings GROUP BY invoice_id
        )
        SELECT h.invoice_id AS id,h.document_id,h.revision,h.invoice_no,h.supplier,h.invoice_date,h.currency,h.status,h.owner,
        COALESCE(t.total_cents,0)::BIGINT AS total_cents,COALESCE(f.findings_count,0) AS findings_count,
        COALESCE(f.reasons,ARRAY[]::TEXT[]) AS reasons,COALESCE(f.owners,ARRAY[]::TEXT[]) AS owners
        FROM invoice_headers h LEFT JOIN totals t USING(invoice_id) LEFT JOIN finding_rollup f USING(invoice_id) {where}
        ORDER BY h.invoice_date DESC,h.imported_at DESC,h.document_id"""
    with db_connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["reasons"] = item.get("reasons") or []
        item["owners"] = item.get("owners") or []
        item["reason"] = ", ".join(item["reasons"])
        item["owner"] = ", ".join(item["owners"]) or item.get("owner") or "Unassigned"
        result.append(_jsonable(item))
    return result


@app.get("/healthz")
def health():
    with db_connect() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "database": "postgresql"}


@app.get("/")
def home():
    path = ROOT / "index.html"
    if not path.exists():
        raise HTTPException(404, "UI not installed yet.")
    return FileResponse(path)


@app.get("/{asset}")
def static_asset(asset: str):
    if asset not in ASSETS - {"index.html"}:
        raise HTTPException(404, "Not found.")
    path = ROOT / asset
    if not path.exists():
        raise HTTPException(404, "Not found.")
    media_type = "text/javascript" if asset.endswith(".js") else "text/css"
    return FileResponse(path, media_type=media_type)


@app.get("/data/{filename}")
def demo_csv(filename: str):
    if filename not in {p.name for p in DATA_DIR.glob("*.csv")}:
        raise HTTPException(404, "Not found.")
    return FileResponse(DATA_DIR / filename, media_type="text/csv; charset=utf-8", filename=filename)


@app.get("/api/sample")
def sample_csv():
    return {name: (DATA_DIR / filename).read_text(encoding="utf-8-sig")
            for name, filename in (("orders", "purchase_orders.csv"), ("receipts", "receipts.csv"), ("invoices", "invoice_lines.csv"))
            if (DATA_DIR / filename).exists()}


@app.get("/api/invoices")
def list_invoices(owner: str | None = None, status: str | None = None, reason: str | None = None, q: str | None = None):
    return _invoice_summaries(owner=owner, status=status, reason=reason, q=q)


@app.get("/api/inbox")
def inbox(owner: str | None = None, status: str | None = None, reason: str | None = None, q: str | None = None):
    findings = []
    with db_connect() as conn:
        clauses = ["f.status='open'"]
        params: list[Any] = []
        if owner:
            clauses.append("f.owner=%s"); params.append(owner)
        if reason:
            clauses.append("f.reason=%s"); params.append(reason)
        if q:
            clauses.append("(h.document_id ILIKE %s OR h.invoice_no ILIKE %s OR h.supplier ILIKE %s)")
            params.extend([f"%{q}%"] * 3)
        if status:
            clauses.append("h.status=%s"); params.append(status)
        rows = conn.execute(
            """SELECT f.finding_id AS id,f.invoice_id,f.line_no,f.reason,f.owner,f.status AS finding_status,
                      f.amount_cents,f.first_seen_at,f.resolved_at,h.document_id,h.revision,h.invoice_no,h.supplier,h.invoice_date,h.currency,h.status AS invoice_status
               FROM invoice_findings f JOIN invoice_headers h USING(invoice_id)
               WHERE """ + " AND ".join(clauses) + " ORDER BY f.first_seen_at,f.finding_id", params).fetchall()
        findings = [_jsonable(dict(r)) for r in rows]
        messages = conn.execute("""SELECT message_id,event_id,finding_id,invoice_id,event_type,owner,subject,body,
                  delivery_status,delivered_at FROM workflow_messages ORDER BY delivered_at DESC,message_id DESC LIMIT 100""").fetchall()
    return {"findings": findings, "messages": [_jsonable(dict(r)) for r in messages]}


@app.get("/api/inbox/messages")
def inbox_messages(limit: int = Query(100, ge=1, le=500)):
    with db_connect() as conn:
        rows = conn.execute("""SELECT message_id,event_id,finding_id,invoice_id,event_type,owner,subject,body,
             delivery_status,delivered_at FROM workflow_messages ORDER BY delivered_at DESC,message_id DESC LIMIT %s""", (limit,)).fetchall()
    return [_jsonable(dict(r)) for r in rows]


@app.get("/api/invoices/{invoice_id}")
def invoice_detail(invoice_id: str):
    with db_connect() as conn:
        invoice = conn.execute("SELECT * FROM invoice_headers WHERE invoice_id=%s", (invoice_id,)).fetchone()
        if not invoice:
            raise HTTPException(404, "Invoice not found.")
        lines = conn.execute("""SELECT e.*,
            (SELECT COALESCE(array_agg(r.receipt_id ORDER BY r.received_on,r.receipt_id),ARRAY[]::TEXT[])
             FROM receipts r WHERE r.po_ref=e.po_ref AND r.po_line=e.po_line AND r.received_on<=CURRENT_DATE) AS receipt_ids,
            e.previously_billed_qty AS approved_qty
            FROM match_evidence e WHERE e.invoice_id=%s ORDER BY e.line_no""", (invoice_id,)).fetchall()
        findings = conn.execute("SELECT * FROM invoice_findings WHERE invoice_id=%s ORDER BY line_no,reason", (invoice_id,)).fetchall()
        revision_findings = conn.execute("""SELECT f.*,h.revision FROM invoice_findings f
            JOIN invoice_headers h USING(invoice_id) WHERE h.document_id=%s ORDER BY h.revision,f.line_no,f.reason""", (invoice["document_id"],)).fetchall()
        history = conn.execute("""SELECT a.*,h.revision FROM invoice_actions a JOIN invoice_headers h USING(invoice_id)
            WHERE h.document_id=%s ORDER BY a.created_at DESC,a.action_id DESC""", (invoice["document_id"],)).fetchall()
        revisions = conn.execute("SELECT invoice_id,document_id,revision,supplier,invoice_no,invoice_date,currency,status,owner,imported_at,status_changed_at FROM invoice_headers WHERE document_id=%s ORDER BY revision", (invoice["document_id"],)).fetchall()
    summary = next((row for row in _invoice_summaries() if row["id"] == invoice_id), {})
    invoice_data = {**dict(invoice), "id": invoice_id,
                    "total_cents": summary.get("total_cents", 0),
                    "findings_count": summary.get("findings_count", 0)}
    for finding in findings:
        finding["message"] = _recommended_action(finding["reason"])
    return {"invoice": _jsonable(invoice_data), "lines": _jsonable([dict(r) for r in lines]),
            "findings": _jsonable([dict(r) for r in findings]),
            "revision_findings": _jsonable([dict(r) for r in revision_findings]),
            "history": _jsonable([dict(r) for r in history]),
            "revisions": _jsonable([dict(r) for r in revisions])}


@app.post("/api/imports/{dataset}")
async def import_endpoint(dataset: str, request: Request, filename: str = ""):
    raw = await request.body()
    if request.headers.get("content-type", "").split(";")[0] not in {"text/csv", "application/octet-stream", "text/plain", "application/vnd.ms-excel", ""}:
        raise HTTPException(415, "Send raw CSV using text/csv or application/octet-stream.")
    return import_csv(dataset, raw, filename, "csv-import")


def _check_finding(conn, invoice_id: str, finding_id: str | None):
    if not finding_id:
        return None
    found = conn.execute("SELECT * FROM invoice_findings WHERE invoice_id=%s AND finding_id=%s", (invoice_id, finding_id)).fetchone()
    if not found:
        raise HTTPException(404, "Finding does not belong to this invoice.")
    return found


def _lock_invoice_purchase_orders(conn, invoice_id: str) -> None:
    keys = conn.execute("SELECT DISTINCT po_ref,po_line FROM invoice_lines WHERE invoice_id=%s ORDER BY po_ref,po_line", (invoice_id,)).fetchall()
    for key in keys:
        # Lock in deterministic order so concurrent approvals serialize on shared PO capacity.
        conn.execute("SELECT po_ref FROM purchase_orders WHERE po_ref=%s AND po_line=%s FOR UPDATE", (key["po_ref"], key["po_line"]))


def _decision(invoice_id: str, action: str, body: DecisionBody, reviewer_key: str | None):
    reviewer = _reviewer(reviewer_key)
    reason = body.reason.strip()
    if len(reason) > MAX_REASON_LENGTH:
        raise HTTPException(400, "reason is too long.")
    if action in {"reject", "override"} and not reason:
        raise HTTPException(400, "A reason is required for reject and override.")
    with db_connect() as conn:
        with conn.transaction():
            if action == "approve":
                _lock_invoice_purchase_orders(conn, invoice_id)
            invoice = conn.execute("SELECT * FROM invoice_headers WHERE invoice_id=%s FOR UPDATE", (invoice_id,)).fetchone()
            if not invoice:
                raise HTTPException(404, "Invoice not found.")
            if action == "approve":
                # Recompute with current receipts and all committed approvals after the PO lock.
                _store_findings(conn, invoice_id)
                invoice = conn.execute("SELECT * FROM invoice_headers WHERE invoice_id=%s", (invoice_id,)).fetchone()
            finding = _check_finding(conn, invoice_id, body.finding_id)
            if action == "override" and not finding:
                raise HTTPException(400, "override requires a finding_id.")
            if invoice["status"] in {"approved", "rejected", "overridden", "superseded"}:
                raise HTTPException(409, "Invoice is already in a terminal state; create a new revision to review changes.")
            if action == "approve":
                open_findings = conn.execute("SELECT finding_id,reason FROM invoice_findings WHERE invoice_id=%s AND status='open' ORDER BY line_no", (invoice_id,)).fetchall()
                if open_findings:
                    raise HTTPException(409, {"error": "open_findings", "details": [{"finding_id": row["finding_id"], "reason": row["reason"]} for row in open_findings]})
                if finding and finding["status"] != "open":
                    raise HTTPException(409, "Finding is already resolved.")
                new_status = "approved"
            elif action == "reject":
                conn.execute("UPDATE invoice_findings SET status='resolved',resolved_at=now() WHERE invoice_id=%s AND status='open'", (invoice_id,))
                new_status = "rejected"
            else:
                if finding["status"] != "open":
                    raise HTTPException(409, "Finding is already resolved.")
                conn.execute("UPDATE invoice_findings SET status='overridden',resolved_at=now() WHERE finding_id=%s", (body.finding_id,))
                remaining = conn.execute("SELECT 1 FROM invoice_findings WHERE invoice_id=%s AND status='open' LIMIT 1", (invoice_id,)).fetchone()
                new_status = "pending_review" if remaining else "matched"
            conn.execute("UPDATE invoice_headers SET status=%s,status_changed_at=now() WHERE invoice_id=%s", (new_status, invoice_id))
            row = conn.execute(
                """INSERT INTO invoice_actions(invoice_id,action,reviewer,reason,finding_id)
                   VALUES (%s,%s,%s,%s,%s) RETURNING action_id""",
                (invoice_id, action, reviewer, reason, body.finding_id),
            ).fetchone()
    return {"invoice": {"id": invoice_id, "status": new_status}, "action": action, "history_id": row["action_id"]}


@app.post("/api/invoices/{invoice_id}/approve")
def approve(invoice_id: str, body: DecisionBody, x_reviewer_key: str | None = Header(default=None)):
    return _decision(invoice_id, "approve", body, x_reviewer_key)


@app.post("/api/invoices/{invoice_id}/reject")
def reject(invoice_id: str, body: DecisionBody, x_reviewer_key: str | None = Header(default=None)):
    return _decision(invoice_id, "reject", body, x_reviewer_key)


@app.post("/api/invoices/{invoice_id}/override")
def override(invoice_id: str, body: DecisionBody, x_reviewer_key: str | None = Header(default=None)):
    return _decision(invoice_id, "override", body, x_reviewer_key)


@app.post("/api/invoices/{invoice_id}/assign")
def assign(invoice_id: str, body: AssignBody, x_reviewer_key: str | None = Header(default=None)):
    reviewer = _reviewer(x_reviewer_key)
    owner = body.owner.strip()
    if not owner:
        raise HTTPException(400, "owner must not be blank.")
    with db_connect() as conn:
        with conn.transaction():
            invoice = conn.execute("SELECT * FROM invoice_headers WHERE invoice_id=%s FOR UPDATE", (invoice_id,)).fetchone()
            if not invoice:
                raise HTTPException(404, "Invoice not found.")
            finding = _check_finding(conn, invoice_id, body.finding_id)
            if body.finding_id:
                if finding["status"] != "open":
                    raise HTTPException(409, "Finding is already resolved.")
                conn.execute("UPDATE invoice_findings SET owner=%s WHERE finding_id=%s", (owner, body.finding_id))
            else:
                conn.execute("UPDATE invoice_headers SET owner=%s WHERE invoice_id=%s", (owner, invoice_id))
            row = conn.execute("INSERT INTO invoice_actions(invoice_id,action,reviewer,reason,finding_id,owner) VALUES (%s,'assign',%s,%s,%s,%s) RETURNING action_id",
                               (invoice_id, reviewer, body.reason[:MAX_REASON_LENGTH], body.finding_id, owner)).fetchone()
    return {"invoice": {"id": invoice_id}, "owner": owner, "history_id": row["action_id"]}


@app.get("/api/owners")
def owners():
    with db_connect() as conn:
        rows = conn.execute("SELECT DISTINCT owner FROM invoice_findings UNION SELECT DISTINCT owner FROM invoice_headers ORDER BY owner").fetchall()
    return [r["owner"] for r in rows]


@app.get("/api/reasons")
def reasons():
    with db_connect() as conn:
        rows = conn.execute("SELECT DISTINCT reason FROM invoice_findings ORDER BY reason").fetchall()
    return [r["reason"] for r in rows]


@app.get("/api/summary")
def summary():
    with db_connect() as conn:
        invoices = conn.execute("""SELECT COUNT(*) AS count,COALESCE(SUM(t.total_cents),0)::BIGINT AS total_cents FROM invoice_headers h
          LEFT JOIN (SELECT invoice_id,SUM(quantity*unit_cents)::BIGINT AS total_cents FROM invoice_lines GROUP BY invoice_id) t USING(invoice_id)""").fetchone()
        statuses = conn.execute("SELECT status,COUNT(*) AS count FROM invoice_headers GROUP BY status").fetchall()
        findings = conn.execute("SELECT COUNT(*) FILTER (WHERE status<>'superseded') AS total,COUNT(*) FILTER (WHERE status='open') AS open,COUNT(*) FILTER (WHERE status='resolved') AS resolved,COUNT(*) FILTER (WHERE status='overridden') AS overridden,COUNT(*) FILTER (WHERE status='superseded') AS superseded FROM invoice_findings").fetchone()
        owner_counts = conn.execute("SELECT owner,COUNT(*) AS count FROM invoice_findings WHERE status='open' GROUP BY owner ORDER BY owner").fetchall()
        outcome_counts = conn.execute("SELECT reason,COUNT(*) AS count FROM invoice_findings WHERE status='open' GROUP BY reason ORDER BY count DESC,reason").fetchall()
        currencies = conn.execute("SELECT currency,COALESCE(SUM(quantity*unit_cents),0)::BIGINT AS invoice_cents FROM invoice_headers h JOIN invoice_lines l USING(invoice_id) GROUP BY currency ORDER BY currency").fetchall()
    return {"invoices": _jsonable(dict(invoices)), "statuses": _jsonable([dict(r) for r in statuses]),
            "findings": _jsonable(dict(findings)), "by_owner": _jsonable([dict(r) for r in owner_counts]),
            "by_reason": _jsonable([dict(r) for r in outcome_counts]), "currencies": _jsonable([dict(r) for r in currencies])}


@app.get("/api/export")
def export_approved():
    with db_connect() as conn:
        rows = conn.execute("""SELECT h.document_id,h.revision,h.supplier,h.invoice_no,h.invoice_date,h.currency,
             l.line_no,l.po_ref,l.po_line,l.quantity,l.unit_cents,l.quantity*l.unit_cents AS line_cents,h.status
             FROM invoice_headers h JOIN invoice_lines l USING(invoice_id)
             WHERE h.status='approved' ORDER BY h.invoice_date,h.document_id,h.revision,l.line_no""").fetchall()
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=["document_id","revision","supplier","invoice_no","invoice_date","currency","line_no","po_ref","po_line","quantity","unit_cents","line_cents","status"])
    writer.writeheader()
    for row in rows:
        writer.writerow(_jsonable(dict(row)))
    return Response(stream.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=approved-invoices.csv"})


def _queue_due_reminders(conn) -> None:
    conn.execute("UPDATE workflow_outbox SET status='ready',claimed_by=NULL,lease_until=NULL WHERE status='claimed' AND lease_until < now()")
    conn.execute("""INSERT INTO workflow_outbox(event_type,idempotency_key,payload)
      SELECT CASE WHEN now()-f.first_seen_at >= interval '72 hours' THEN 'finding.escalation' ELSE 'finding.overdue' END,
             'finding:'||f.finding_id||':'||CASE WHEN now()-f.first_seen_at >= interval '72 hours' THEN 'escalation' ELSE 'overdue' END||':'||to_char(current_date,'YYYY-MM-DD'),
             jsonb_build_object('invoice_id',h.invoice_id,'document_id',h.document_id,'revision',h.revision,
               'invoice_no',h.invoice_no,'supplier',h.supplier,'line_no',f.line_no,'finding_id',f.finding_id,
               'reason',f.reason,'owner',f.owner,'first_seen_at',f.first_seen_at,
               'due_at',f.first_seen_at + interval '24 hours',
               'age_hours',floor(extract(epoch FROM (now()-f.first_seen_at))/3600)::int,
               'recommended_action',CASE WHEN f.reason='Receipt shortfall' THEN 'Confirm the delivery quantity and date with Warehouse.'
                    WHEN f.reason='Unit price mismatch' THEN 'Verify the approved PO rate with Finance.'
                    ELSE 'Review this open exception and document the resolution.' END,
               'subject',CASE WHEN now()-f.first_seen_at >= interval '72 hours' THEN 'Escalation: ' ELSE 'Overdue: ' END||f.reason||' — '||h.invoice_no,
               'body',h.supplier||' invoice '||h.invoice_no||' remains open for '||floor(extract(epoch FROM (now()-f.first_seen_at))/3600)::int||' hours. Owner: '||f.owner||'. Reason: '||f.reason||'.')
      FROM invoice_findings f JOIN invoice_headers h USING(invoice_id)
      WHERE f.status='open' AND f.first_seen_at <= now()-interval '24 hours'
      ON CONFLICT(idempotency_key) DO NOTHING""")


@app.post("/api/workflows/outbox/claim")
def claim_outbox(body: ClaimBody, x_workflow_key: str | None = Header(default=None)):
    _workflow(x_workflow_key)
    if body.event_types and any(item not in {"finding.created", "finding.overdue", "finding.escalation"} for item in body.event_types):
        raise HTTPException(400, "Unsupported event type.")
    with db_connect() as conn:
        with conn.transaction():
            _queue_due_reminders(conn)
            if body.event_types:
                rows = conn.execute("""WITH chosen AS (
                  SELECT event_id FROM workflow_outbox WHERE status='ready' AND available_at<=now() AND event_type=ANY(%s)
                  ORDER BY event_id LIMIT %s FOR UPDATE SKIP LOCKED
                ) UPDATE workflow_outbox o SET status='claimed',attempts=o.attempts+1,claimed_by=%s,lease_until=now()+interval '2 minutes'
                  FROM chosen WHERE o.event_id=chosen.event_id RETURNING o.event_id,o.event_type,o.idempotency_key,o.payload,o.attempts""",
                  (body.event_types, body.limit, body.worker_id)).fetchall()
            else:
                rows = conn.execute("""WITH chosen AS (
                  SELECT event_id FROM workflow_outbox WHERE status='ready' AND available_at<=now()
                  ORDER BY event_id LIMIT %s FOR UPDATE SKIP LOCKED
                ) UPDATE workflow_outbox o SET status='claimed',attempts=o.attempts+1,claimed_by=%s,lease_until=now()+interval '2 minutes'
                  FROM chosen WHERE o.event_id=chosen.event_id RETURNING o.event_id,o.event_type,o.idempotency_key,o.payload,o.attempts""",
                  (body.limit, body.worker_id)).fetchall()
    return {"events": _jsonable([dict(r) for r in rows])}


@app.post("/api/workflows/outbox/{event_id}/ack")
def ack_event(event_id: int, body: AckBody, x_workflow_key: str | None = Header(default=None)):
    _workflow(x_workflow_key)
    if body.outcome != "simulated":
        raise HTTPException(400, "Only simulated local inbox deliveries are supported; no external messages are sent.")
    with db_connect() as conn:
        with conn.transaction():
            event = conn.execute("SELECT * FROM workflow_outbox WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not event:
                raise HTTPException(404, "Outbox event not found.")
            if event["status"] == "delivered":
                saved = conn.execute("SELECT message_id FROM workflow_messages WHERE event_id=%s", (event_id,)).fetchone()
                return {"event_id": event_id, "status": "delivered", "message_id": saved["message_id"] if saved else None}
            if event["status"] != "claimed" or event["claimed_by"] != body.worker_id:
                raise HTTPException(409, "Event is not leased to this worker.")
            payload = event["payload"]
            inserted = conn.execute("""INSERT INTO workflow_messages(event_id,finding_id,invoice_id,event_type,owner,subject,body,delivery_status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'simulated') ON CONFLICT(event_id) DO NOTHING RETURNING message_id""",
                (event_id,payload.get("finding_id"),payload.get("invoice_id"),event["event_type"],payload.get("owner"),payload.get("subject","Workflow update"),payload.get("body",""))).fetchone()
            conn.execute("UPDATE workflow_outbox SET status='delivered',delivered_at=now(),lease_until=NULL WHERE event_id=%s", (event_id,))
            message = inserted or conn.execute("SELECT message_id FROM workflow_messages WHERE event_id=%s", (event_id,)).fetchone()
    return {"event_id": event_id, "status": "delivered", "delivery_status": "simulated", "message_id": message["message_id"]}


@app.post("/api/workflows/outbox/{event_id}/retry")
def retry_event(event_id: int, body: RetryBody, x_workflow_key: str | None = Header(default=None)):
    _workflow(x_workflow_key)
    with db_connect() as conn:
        with conn.transaction():
            event = conn.execute("SELECT * FROM workflow_outbox WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not event:
                raise HTTPException(404, "Outbox event not found.")
            if event["status"] != "claimed" or event["claimed_by"] != body.worker_id:
                raise HTTPException(409, "Event is not leased to this worker.")
            dead = event["attempts"] >= 6
            delay_seconds = min(3600, 30 * (2 ** max(0, event["attempts"] - 1)))
            updated = conn.execute("""UPDATE workflow_outbox SET status=%s,available_at=now()+(%s * interval '1 second'),
                claimed_by=NULL,lease_until=NULL,last_error=%s WHERE event_id=%s RETURNING status,attempts,available_at""",
                ("dead" if dead else "ready", delay_seconds, body.error.strip(), event_id)).fetchone()
    return {"event_id": event_id, "status": updated["status"], "attempts": updated["attempts"], "available_at": updated["available_at"].isoformat()}


@app.post("/api/demo/reset")
def reset_demo(x_reviewer_key: str | None = Header(default=None)):
    _reviewer(x_reviewer_key)
    if ENVIRONMENT == "production":
        raise HTTPException(403, "Demo reset is disabled in production.")
    with db_connect() as conn:
        with conn.transaction():
            conn.execute("TRUNCATE workflow_messages,workflow_outbox,invoice_actions,invoice_findings,invoice_lines,invoice_headers,receipts,purchase_orders,import_batches RESTART IDENTITY CASCADE")
    seed_if_empty()
    return {"status": "reset", "invoices": len(_invoice_summaries())}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8792")), reload=False)
