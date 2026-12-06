import unittest
from monitor import risk, volume


class RulesTest(unittest.TestCase):
    def test_risk_boundaries(self):
        prior = {"id": "a", "ready": True, "auc": {"as_month/1m7": "0.6500"}, "psi": "0.01"}
        current = {"id": "b", "ready": True, "bins": [10] * 10,
                   "auc": {"as_month/1m7": "0.6495"}, "psi": "0.015"}
        self.assertEqual([a["rule"] for a in risk([prior, current])], ["auc_drop"])
        self.assertEqual(risk([prior, {"id": "b", "ready": False}])[0]["rule"], "late")

    def test_volume_ignores_partial_period(self):
        rows = [{"id": "a", "complete": True, "usd": 100},
                {"id": "b", "complete": True, "usd": 75},
                {"id": "c", "complete": False, "usd": 10}]
        self.assertEqual(volume(rows, 25)[0]["change_pct"], -25)
        self.assertEqual(volume(rows, 25)[0]["period"], "b")
