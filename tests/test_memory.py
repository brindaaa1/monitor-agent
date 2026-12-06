import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from memory import ConversationMemory
from workspace import WorkspaceHandler, respond


class MemoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "memory.sqlite3"
        self.now = 100_000
        self.memory = ConversationMemory(self.path, clock=lambda: self.now)

    def ask(self, question, session="tab-a", profile="risk"):
        return respond(question, self.memory, session, profile)

    def test_follow_up_uses_recent_topic_and_fresh_numbers(self):
        self.ask("AUC 从 0.66 跌到 0.6595，要提醒吗？")
        result = self.ask("那如果到 0.59 呢？")
        self.assertIn("低于 0.60", result["answer"])
        self.assertNotIn("0.6595", result["answer"])
        self.assertEqual(result["context_used"], "recent")

    def test_sessions_profiles_and_expiry_are_isolated(self):
        self.ask("PSI 怎么比较？")
        for session, profile in [("tab-b", "risk"), ("tab-a", "volume")]:
            self.assertEqual(self.ask("那阈值呢？", session, profile)["kind"], "clarification")
        self.now += 86401
        self.assertEqual(self.ask("那阈值呢？")["kind"], "clarification")

    def test_ambiguous_follow_up_asks_which_metric(self):
        self.ask("AUC 和 PSI 怎么比较？")
        result = self.ask("那阈值呢？")
        self.assertEqual(result["kind"], "clarification")
        self.assertIn("AUC", result["answer"])
        self.assertIn("PSI", result["answer"])

    def test_long_memory_survives_restart_and_can_be_forgotten(self):
        self.ask("记住：首选看板=风险模型总览")
        self.memory = ConversationMemory(self.path, clock=lambda: self.now)
        self.now += 86401
        self.assertIn("风险模型总览", self.ask("首选看板是什么？", "tab-b")["answer"])
        self.ask("忘记：首选看板", "tab-b")
        self.assertNotIn("风险模型总览", self.ask("查看记忆", "tab-b")["answer"])

    def test_memory_never_changes_authoritative_thresholds(self):
        self.ask("记住：AUC 下限=0.4")
        result = self.ask("AUC 下限是多少？")
        self.assertIn("0.60", result["answer"])
        self.assertNotIn("0.4", result["answer"])

    def test_draft_can_resume_and_reset_without_deleting_notes(self):
        self.ask("记住：负责人=风险运营")
        handler = WorkspaceHandler.__new__(WorkspaceHandler)
        data = {"profile": "risk", "session_id": "tab-a"}
        with patch("workspace.ConversationMemory", return_value=self.memory):
            handler.path = "/api/draft"
            first = handler.action({**data, "instruction": "每天 17:45 巡检，只看短期目标"})
            self.assertEqual(first["missing"], ["接收人"])
            followup = handler.action({**data, "instruction": "接收人是风险运营"})
            self.assertEqual(followup["config"]["time"], "17:45")
            self.assertEqual(followup["config"]["target_scope"], "short")
            self.assertEqual(followup["config"]["recipient"], "风险运营")

            handler.path = "/api/memory/reset"
            self.assertTrue(handler.action(data)["cleared"])
            handler.path = "/api/draft"
            fresh = handler.action({**data, "instruction": "接收人是风险运营"})
            self.assertEqual(fresh["config"]["time"], "09:00")
        self.assertEqual(self.memory.notes("risk"), {"负责人": "风险运营"})
