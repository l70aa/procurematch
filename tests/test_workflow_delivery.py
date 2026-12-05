"""Outbox and local-inbox integration checks for n8n workflow contracts."""
import csv
import io
import json
import os
import unittest
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen


@unittest.skipUnless(os.getenv("PM_TEST_URL"), "Set PM_TEST_URL to an isolated test server")
class WorkflowDeliveryAcceptance(unittest.TestCase):
    def setUp(self):
        self.base = os.environ["PM_TEST_URL"].rstrip("/")
        self.reviewer_key = os.environ["REVIEWER_API_KEY"]
        self.workflow_key = os.environ["WORKFLOW_API_KEY"]
        self.prefix = "WF-QA-" + uuid.uuid4().hex[:10]

    def call(self, path, body=None, *, key=None, auth_header="X-Reviewer-Key", mime="application/json"):
        headers = {"Content-Type": mime}
        if key:
            headers[auth_header] = key
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        request = Request(self.base + path, data=data, headers=headers)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
            return response.status, json.loads(raw) if "json" in content_type else raw.decode()

    def upload(self, dataset, rows):
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        status, body = self.call("/api/imports/" + dataset, stream.getvalue().encode(),
                                 key=self.reviewer_key, mime="text/csv")
        self.assertIn(status, (200, 201, 202), body)

    def create_findings(self, suffix):
        po = f"{self.prefix}-{suffix}"
        document = f"{self.prefix}-{suffix}"
        self.upload("purchase_orders", [dict(po_ref=po, po_line=1, supplier=self.prefix,
                                                quantity=10, unit_cents=5000, currency="USD")])
        self.upload("receipts", [dict(receipt_id=po+"-R1", po_ref=po, po_line=1,
                                        received_on="2026-12-01", quantity=5)])
        self.upload("invoice_lines", [dict(document_id=document, supplier=self.prefix,
                                              invoice_no=document, invoice_date="2026-12-02",
                                              line_no=1, po_ref=po, po_line=1, quantity=10,
                                              unit_cents=5200, currency="USD")])
        return document

    def claim(self, worker_id, event_type, limit=100):
        status, body = self.call("/api/workflows/outbox/claim", {
            "worker_id": worker_id, "limit": limit, "event_types": [event_type]
        }, key=self.workflow_key, auth_header="X-Workflow-Key")
        self.assertEqual(status, 200, body)
        return body["events"]

    def test_assignment_is_idempotently_written_to_local_inbox(self):
        document = self.create_findings("assign")
        worker = "n8n-test-" + uuid.uuid4().hex[:8]
        events = [e for e in self.claim(worker, "finding.created")
                  if e["payload"].get("document_id") == document]
        self.assertGreaterEqual(len(events), 2, events)
        for event in events:
            status, first = self.call(f"/api/workflows/outbox/{event['event_id']}/ack",
                                      {"worker_id": worker, "outcome": "simulated"}, key=self.workflow_key, auth_header="X-Workflow-Key")
            self.assertEqual(status, 200, first)
            status, replay = self.call(f"/api/workflows/outbox/{event['event_id']}/ack",
                                       {"worker_id": worker, "outcome": "simulated"}, key=self.workflow_key, auth_header="X-Workflow-Key")
            self.assertEqual(status, 200, replay)
            self.assertEqual(first["message_id"], replay["message_id"])
        status, messages = self.call("/api/inbox/messages", key=self.reviewer_key)
        self.assertEqual(status, 200, messages)
        written = [message for message in messages if message["event_type"] == "finding.created"
                   and message["finding_id"].startswith(document + "::")]
        self.assertEqual(len(written), len(events))
        self.assertTrue(all(message["delivery_status"] == "simulated" for message in written))

    def test_failed_delivery_is_returned_to_the_retry_queue(self):
        document = self.create_findings("retry")
        worker = "n8n-retry-test-" + uuid.uuid4().hex[:8]
        events = [e for e in self.claim(worker, "finding.created")
                  if e["payload"].get("document_id") == document]
        self.assertTrue(events)
        event = events[0]
        status, result = self.call(f"/api/workflows/outbox/{event['event_id']}/retry",
                                   {"worker_id": worker, "error": "simulated inbox write failure"},
                                   key=self.workflow_key, auth_header="X-Workflow-Key")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["attempts"], event["attempts"])


if __name__ == "__main__":
    unittest.main()
