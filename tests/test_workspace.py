import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from workspace import WorkspaceHandler, answer, draft, observations, summarize


class WorkspaceTest(unittest.TestCase):
    def test_auc_question(self):
        result = answer("0.6600 跌到 0.6595 要提醒吗？")
        self.assertIn("5 bp", result)
        self.assertIn("0.60", result)
        self.assertIn("提醒", result)

    def test_follow_up_and_confirmation(self):
        config = {"profile": "volume", "confirmed": True, "source": "test"}
        changes, missing = draft(config, "每天17:30，周成交量变化达到30%提醒我")
        self.assertEqual(changes["threshold_pct"], 30)
        self.assertEqual(changes["time"], "17:30")
        self.assertEqual(missing, ["接收人"])
        updated, missing = draft(changes, "接收人是运营组")
        self.assertFalse(missing)
        self.assertEqual(updated["recipient"], "运营组")
        self.assertNotIn("confirmed", updated)

    def test_dune_comparison_uses_completed_weeks(self):
        rows = [{"id": "2026-11-16", "usd": 100, "complete": True},
                {"id": "2026-11-23", "usd": 125, "complete": True},
                {"id": "2026-11-30", "usd": 5, "complete": False}]
        result = summarize(rows)
        self.assertEqual(result["change"], 25)
        self.assertEqual(result["latest"]["id"], "2026-11-23")

    def test_confirm_writes_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "volume.json"
            with patch("workspace.config_path", return_value=path):
                handler = WorkspaceHandler.__new__(WorkspaceHandler)
                handler.path = "/api/confirm"
                result = handler.action({"profile": "volume", "config": {
                    "profile": "volume", "source": "demo", "threshold_pct": 30,
                    "time": "17:30", "recipient": "运营组",
                }})
            self.assertTrue(result["config"]["confirmed"])
            self.assertIn('"confirmed": true', path.read_text())

    def test_live_data_routes_to_authorized_dune_query(self):
        config = {"profile": "volume", "dune_query_id": 42}
        rows = [{"id": "2026-11-23", "complete": True, "usd": "100"}]
        with patch.dict("os.environ", {"DUNE_API_KEY": "test-key"}):
            with patch("workspace.dune_result", return_value={"rows": rows}) as get_rows:
                self.assertEqual(observations(config, "live", "test-key")["rows"], rows)
        self.assertEqual(get_rows.call_args.args[0], 42)
        self.assertEqual(get_rows.call_args.args[2], "test-key")
