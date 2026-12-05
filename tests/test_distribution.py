import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / "workflows"


class WorkflowDistributionTests(unittest.TestCase):
    def load(self, filename):
        return json.loads((WORKFLOWS / filename).read_text(encoding="utf-8"))

    def test_two_importable_workflows_have_valid_graphs(self):
        names = {path.name for path in WORKFLOWS.glob("*.json")}
        self.assertEqual(names, {"finding-assignment.json", "overdue-reminders.json"})
        for filename in sorted(names):
            with self.subTest(workflow=filename):
                workflow = self.load(filename)
                nodes = {node["name"]: node for node in workflow["nodes"]}
                self.assertFalse(workflow["active"])
                self.assertTrue(any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in nodes.values()))
                self.assertTrue(any(n["type"] == "n8n-nodes-base.code" for n in nodes.values()))
                self.assertGreaterEqual(len(nodes), 5)
                for source, connections in workflow["connections"].items():
                    self.assertIn(source, nodes)
                    for outputs in connections["main"]:
                        for edge in outputs:
                            self.assertIn(edge["node"], nodes)

    def test_finding_assignment_claims_only_new_findings_and_acks_idempotently(self):
        workflow = self.load("finding-assignment.json")
        raw = json.dumps(workflow)
        self.assertIn("finding.created", raw)
        self.assertIn("idempotency_key", raw)
        self.assertIn("/api/workflows/outbox/claim", raw)
        self.assertIn("/ack", raw)
        self.assertIn("/retry", raw)
        self.assertIn("assignment", raw)
        ack = next(n for n in workflow["nodes"] if n["name"] == "Save Assignment to Local Inbox")
        self.assertEqual(ack["onError"], "continueErrorOutput")
        self.assertIn("outcome: 'simulated'", ack["parameters"]["jsonBody"])
        self.assertEqual(workflow["connections"][ack["name"]]["main"][1][0]["node"], "Schedule Assignment Retry")

    def test_overdue_flow_creates_reminder_and_escalation_in_local_inbox(self):
        workflow = self.load("overdue-reminders.json")
        raw = json.dumps(workflow)
        self.assertIn("finding.overdue", raw)
        self.assertIn("finding.escalation", raw)
        self.assertIn("hoursInterval", raw)
        self.assertIn("'finding.overdue'", raw)
        self.assertIn("'finding.escalation'", raw)
        self.assertIn("/api/workflows/outbox/claim", raw)
        self.assertIn("/ack", raw)
        self.assertIn("/retry", raw)
        api = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("'age_hours'", api)
        self.assertIn("workflow_messages", api)
        ack = next(n for n in workflow["nodes"] if n["name"] == "Save Reminder to Local Inbox")
        self.assertEqual(ack["onError"], "continueErrorOutput")
        self.assertIn("outcome: 'simulated'", ack["parameters"]["jsonBody"])
        self.assertEqual(workflow["connections"][ack["name"]]["main"][1][0]["node"], "Schedule Reminder Retry")

    def test_workflows_keep_deliveries_local_and_authenticate_api_calls(self):
        for filename in ("finding-assignment.json", "overdue-reminders.json"):
            raw = json.dumps(self.load(filename))
            self.assertIn("X-Workflow-Key", raw)
            self.assertIn("$env.WORKFLOW_API_KEY", raw)
            self.assertIn("invoice-match-desk:8792", raw)
            self.assertIn("PROCUREMATCH_API_BASE_URL", raw)
            self.assertNotIn("gmail", raw.lower())
            self.assertNotIn("slack", raw.lower())
            self.assertIn('"saveDataSuccessExecution": "none"', raw)
            self.assertIn('"saveDataErrorExecution": "none"', raw)

    def test_compose_keeps_api_private_and_persists_state(self):
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("invoice-match-desk:", compose)
        self.assertIn("n8n:", compose)
        self.assertIn("n8n-db:", compose)
        self.assertIn("n8n_data:", compose)
        self.assertIn("n8n_db:", compose)
        self.assertIn("WORKFLOW_API_KEY", compose)
        self.assertIn("N8N_ENCRYPTION_KEY", compose)
        self.assertIn('"127.0.0.1:${N8N_PORT:-5678}:5678"', compose)
        self.assertIn('"127.0.0.1:${APP_PORT:-8792}:8792"', compose)
        self.assertIn('"127.0.0.1:${POSTGRES_PORT:-55440}:5432"', compose)


if __name__ == "__main__":
    unittest.main()
