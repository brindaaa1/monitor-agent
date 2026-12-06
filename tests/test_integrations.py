import unittest
from datetime import date, datetime, timezone
from integrations import due_day, normalize_dune, proposal


class IntegrationTest(unittest.TestCase):
    def test_only_closed_weeks(self):
        rows = [{"week_start": "2026-11-23", "volume_usd": 100},
                {"week_start": "2026-11-30", "volume_usd": 4}]
        self.assertEqual([row["complete"] for row in normalize_dune(rows, date(2026, 12, 6))],
                         [True, False])

    def test_schedule_local_time(self):
        now = datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc)
        self.assertEqual(due_day({"time": "09:00", "timezone": "Asia/Shanghai"}, now),
                         "2026-12-06")

    def test_proposal_preserves_source_and_requires_confirmation(self):
        config = {"profile": "volume", "source": "https://example.com", "confirmed": True}
        updated = proposal(config, {"threshold_pct": 30, "time": "17:00", "recipient": "ops"})
        self.assertEqual(updated["threshold_pct"], 30)
        self.assertEqual(updated["source"], config["source"])
        self.assertNotIn("confirmed", updated)

    def test_dune_result_uses_execution_date_and_public_columns(self):
        import json
        from unittest.mock import patch
        from integrations import dune_result

        response = {
            "query_id": 42,
            "state": "QUERY_STATE_COMPLETED",
            "execution_ended_at": "2026-04-29T09:00:00.724658237Z",
            "result": {"rows": [
                {"week": "2026-04-20 00:00:00", "usd": 100},
                {"week": "2026-04-27 00:00:00", "usd": 20},
            ]},
        }
        with patch("integrations.request_json", return_value=json.dumps(response).encode()):
            result = dune_result(42, date(2026, 12, 6), "test-key")
        self.assertEqual(result["source"], "https://dune.com/queries/42")
        self.assertEqual(result["executed_at"], "2026-04-29T09:00:00.724658237Z")
        self.assertEqual([row["complete"] for row in result["rows"]], [True, False])

    def test_dune_unauthorized_diagnosis(self):
        from urllib.error import HTTPError
        from unittest.mock import patch
        from integrations import DuneError, dune_result

        with patch("integrations.request_json", side_effect=HTTPError("", 401, "", {}, None)):
            with self.assertRaisesRegex(DuneError, "401.*API Key"):
                dune_result(42, date(2026, 12, 6), "test-key")

    def test_llm_credentials_can_be_supplied_for_current_session(self):
        import json
        from unittest.mock import patch
        from integrations import interpret

        payload = {"choices": [{"message": {"content": '{"time":"17:30"}'}}]}
        with patch("integrations.request_json", return_value=json.dumps(payload).encode()) as call:
            draft = interpret({"profile": "volume"}, "改到17:30", "", api_key="test-key", model="test-model")
        self.assertEqual(draft["time"], "17:30")
        self.assertEqual(call.call_args.args[1]["Authorization"], "Bearer test-key")
        self.assertEqual(call.call_args.args[2]["model"], "test-model")
        self.assertNotIn("test-key", json.dumps(draft))
