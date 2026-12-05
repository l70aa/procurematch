"""Exercise the live HTTP contract in an isolated, disposable ProcureMatch database."""
import csv
import io
import json
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


@unittest.skipUnless(os.getenv("PM_TEST_URL"), "Set PM_TEST_URL to an isolated test server")
class LiveAcceptance(unittest.TestCase):
    def setUp(self):
        self.base = os.environ["PM_TEST_URL"].rstrip("/")
        self.key = os.environ["REVIEWER_API_KEY"]
        self.prefix = "QA-" + uuid.uuid4().hex[:10]

    def call(self, path, data=None, mime="application/json", auth=True):
        headers = {"Content-Type": mime}
        if auth:
            headers["X-Reviewer-Key"] = self.key
        if isinstance(data, dict):
            data = json.dumps(data)
        req = Request(self.base + path, data=None if data is None else data.encode(), headers=headers)
        try:
            response = urlopen(req, timeout=30)
        except HTTPError as err:
            response = err
        with response:
            body = response.read().decode("utf-8-sig")
            if "json" in response.headers.get("Content-Type", ""):
                body = json.loads(body)
            return response.status if hasattr(response, "status") else response.code, body

    def batch(self, source, rows):
        buf = io.StringIO(newline="")
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        return self.call("/api/imports/" + source, buf.getvalue(), "text/csv")

    def order(self, units=100):
        return dict(po_ref=self.prefix, po_line=1, supplier=self.prefix, quantity=units, unit_cents=5000, currency="USD")

    def receipt(self, suffix, units):
        return dict(receipt_id=self.prefix+suffix, po_ref=self.prefix, po_line=1, received_on="2026-01-15", quantity=units)

    def invoice(self, suffix="", units=100, cents=5200, revision=1):
        return dict(document_id=self.prefix+suffix, supplier=self.prefix, invoice_no=self.prefix+suffix,
                    invoice_date="2026-01-10", line_no=1, po_ref=self.prefix, po_line=1, quantity=units,
                    unit_cents=cents, currency="USD", revision=revision)

    def insert(self, source, rows):
        status, body = self.batch(source, rows)
        self.assertIn(status, (200, 201, 202), body)
        return body

    def current(self, suffix=""):
        status, invoices = self.call("/api/invoices")
        self.assertEqual(status, 200, invoices)
        versions = [i for i in invoices if i["document_id"] == self.prefix+suffix]
        return max(versions, key=lambda item: item["revision"])

    def detail(self, invoice):
        status, body = self.call("/api/invoices/" + quote(invoice["id"], safe=""))
        self.assertEqual(status, 200, body)
        return body

    def decide(self, invoice, action, auth=True):
        return self.call("/api/invoices/"+quote(invoice["id"], safe="")+"/"+action, {"reason":"Acceptance test review"}, auth=auth)

    def test_two_independent_findings_revision_and_export(self):
        self.insert("purchase_orders", [self.order()])
        self.insert("receipts", [self.receipt("A", 80)])
        invoice = self.invoice()
        self.insert("invoice_lines", [invoice])
        self.insert("invoice_lines", [invoice])
        original = self.current()
        self.assertEqual((original["total_cents"], original["findings_count"]), (520000, 2))
        self.assertGreaterEqual(self.decide(original, "approve")[0], 400)
        self.insert("receipts", [self.receipt("B", 20)])
        self.assertEqual(self.current()["findings_count"], 1)
        self.insert("invoice_lines", [self.invoice(cents=5000, revision=2)])
        corrected = self.current()
        self.assertEqual((corrected["total_cents"], corrected["findings_count"]), (500000, 0))
        self.assertIn(self.decide(corrected, "approve", auth=False)[0], (401, 403))
        status, body = self.decide(corrected, "approve")
        self.assertEqual(status, 200, body)
        original_detail = self.detail(original)
        self.assertTrue(original_detail["lines"])
        self.assertEqual(original_detail["invoice"]["status"], "superseded")
        self.assertFalse(any(finding["status"] == "open" for finding in original_detail["findings"]))
        self.assertEqual(self.decide(original, "approve")[0], 409)
        self.assertIn(self.prefix, self.call("/api/export")[1])

    def test_override_requires_separate_explicit_approval(self):
        self.insert("purchase_orders", [self.order()])
        self.insert("receipts", [self.receipt("A", 100)])
        self.insert("invoice_lines", [self.invoice()])
        invoice = self.current()
        findings = self.detail(invoice)["findings"]
        self.assertEqual(len(findings), 1, findings)
        status, body = self.call(
            "/api/invoices/" + quote(invoice["id"], safe="") + "/override",
            {"reason": "Price adjustment authorized for this delivery",
             "finding_id": findings[0].get("finding_id") or findings[0]["id"]},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(self.current()["status"], "matched")
        self.assertNotIn(self.prefix, self.call("/api/export")[1])
        status, body = self.decide(invoice, "approve")
        self.assertEqual(status, 200, body)
        self.assertIn(self.prefix, self.call("/api/export")[1])

    def test_atomic_validation(self):
        broken = dict(self.order(), po_line=2, quantity=-1)
        status, _ = self.batch("purchase_orders", [self.order(), broken])
        self.assertGreaterEqual(status, 400)
        self.insert("invoice_lines", [self.invoice()])
        detail = self.detail(self.current())
        self.assertTrue(any("missing" in str(f).lower() for f in detail["findings"]), detail)

    def test_concurrent_competing_approvals(self):
        self.insert("purchase_orders", [self.order(100)])
        self.insert("receipts", [self.receipt("A", 100)])
        for suffix in ("A", "B"):
            self.insert("invoice_lines", [self.invoice(suffix, units=75, cents=5000)])
        invoices = [self.current("A"), self.current("B")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda i:self.decide(i, "approve")[0], invoices))
        self.assertEqual(sorted(results), [200, 409], results)
        self.assertTrue(all(code < 500 for code in results), results)


if __name__ == "__main__":
    unittest.main()
