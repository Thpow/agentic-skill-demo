import unittest
from unittest.mock import patch

from demo import models

CONFIG_OPTIONS = [
    {"id": "mode", "category": "mode", "type": "select",
     "currentValue": "auto",
     "options": [{"value": "auto", "name": "Auto"}]},
    {"id": "model", "category": "model", "type": "select",
     "currentValue": "swe-2-high",
     "options": [
         {"value": "swe-2-high", "name": "SWE-2 High",
          "supportsImages": True},
         {"value": "claude-opus-5-5-max", "name": "Claude Opus 5.5 Max"},
         {"value": "glm-5-3-max", "name": "GLM 5.3 Max"},
     ]},
]


class TestParseModelConfig(unittest.TestCase):
    def test_from_session_new_result(self):
        out = models.parse_model_config(
            {"sessionId": "s1", "configOptions": CONFIG_OPTIONS})
        self.assertEqual(out["currentValue"], "swe-2-high")
        self.assertEqual([m["value"] for m in out["models"]],
                         ["swe-2-high", "claude-opus-5-5-max", "glm-5-3-max"])
        self.assertEqual(out["models"][0]["name"], "SWE-2 High")
        self.assertTrue(out["models"][0]["supportsImages"])
        self.assertIsNone(out["models"][1]["supportsImages"])

    def test_from_config_option_update_notification(self):
        notif = [{"method": "session/update", "params": {
            "update": {"sessionUpdate": "config_option_update",
                       "configOptions": CONFIG_OPTIONS}}}]
        out = models.parse_model_config({"sessionId": "s1"}, notif)
        self.assertEqual(out["currentValue"], "swe-2-high")
        self.assertEqual(len(out["models"]), 3)

    def test_missing_raises(self):
        with self.assertRaises(RuntimeError):
            models.parse_model_config({"sessionId": "s1"}, [])
        with self.assertRaises(RuntimeError):
            models.parse_model_config(None, None)


class TestListModelsFallback(unittest.TestCase):
    def setUp(self):
        models._mem["at"] = 0.0
        models._mem["data"] = None

    def test_disk_cache_fallback(self):
        cache = {"currentValue": "swe-2-high",
                 "models": [{"value": "swe-2-high", "name": "SWE-2 High"}]}
        with patch.object(models, "_probe_live",
                          side_effect=RuntimeError("down")), \
             patch.object(models, "_read_disk_cache", return_value=cache):
            out = models.list_models("exe", "key", force=True)
        self.assertEqual(out["source"], "cache")
        self.assertEqual(out["default"], "swe")
        self.assertEqual(out["currentValue"], "swe-2-high")
        self.assertEqual(out["models"][0]["value"], "swe-2-high")

    def test_static_fallback(self):
        with patch.object(models, "_probe_live",
                          side_effect=RuntimeError("down")), \
             patch.object(models, "_read_disk_cache", return_value=None):
            out = models.list_models("exe", "key", force=True)
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["default"], "swe")
        self.assertEqual(out["models"], models.FALLBACK_MODELS)

    def test_live_probe_stores_default(self):
        live = {"currentValue": "swe-2-high",
                "models": [{"value": "swe-2-high", "name": "SWE-2 High"}]}
        with patch.object(models, "_probe_live", return_value=dict(live)), \
             patch.object(models, "_write_disk_cache"):
            out = models.list_models("exe", "key", force=True)
        self.assertEqual(out["source"], "live")
        self.assertEqual(out["default"], "swe")


if __name__ == "__main__":
    unittest.main()
