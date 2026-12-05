"""Offline regression tests for lightweight PII-free structured JSON telemetry."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

import telemetry as tm  # noqa: E402


class TestStructuredTelemetry(unittest.TestCase):
    def test_url_derivation_and_opt_in_gates(self) -> None:
        base_env = {
            "PI_MAAPETIT_COASTAL_SAMPLES": "1",
            "PI_MAAPETIT_DEV_MODE": "0",
            "PI_MAAPETIT_COASTAL_UPLOAD_URL": "https://diagnostics.maanikki.cn/maapetit-diagnostics/coastal-samples/upload",
            "PI_MAAPETIT_TELEMETRY_URL": "",
        }
        with patch.dict(os.environ, base_env, clear=False):
            self.assertEqual(
                tm.resolve_telemetry_url(),
                "https://diagnostics.maanikki.cn/maapetit-diagnostics/telemetry/events",
            )
            self.assertTrue(tm.telemetry_enabled())

        with patch.dict(os.environ, {**base_env, "PI_MAAPETIT_DEV_MODE": "1"}, clear=False):
            self.assertFalse(tm.telemetry_enabled())

        with patch.dict(os.environ, {**base_env, "PI_MAAPETIT_COASTAL_SAMPLES": "0"}, clear=False):
            self.assertFalse(tm.telemetry_enabled())

    def test_sanitization_redacts_paths_and_bounds_depth(self) -> None:
        raw = {
            "action": "maapetit.coastal_fishing",
            "bad_path": r"C:\Users\alice\Desktop\secret.png",
            "unc_path": r"\\server\share\file",
            "long_str": "x" * 120,
            "nan_val": float("nan"),
            "metrics": {"casts": 12, "catches": 9, "ratio": 0.751234},
        }
        clean = tm._sanitize_value(raw)
        self.assertEqual(clean["action"], "maapetit.coastal_fishing")
        self.assertEqual(clean["bad_path"], "<redacted>")
        self.assertEqual(clean["unc_path"], "<redacted>")
        self.assertEqual(len(clean["long_str"]), 64)
        self.assertNotIn("nan_val", clean)
        self.assertEqual(clean["metrics"]["ratio"], 0.751)

    def test_aspect_classification_and_perf_summary(self) -> None:
        self.assertEqual(tm._classify_aspect(1280, 720), "16:9")
        self.assertEqual(tm._classify_aspect(1152, 720), "16:10")
        self.assertEqual(tm._classify_aspect(1720, 720), "21:9+")
        self.assertEqual(tm._classify_aspect(960, 720), "4:3")

        for ms in (12.0, 15.0, 18.0, 22.0, 40.0):
            tm.record_perf_sample("capture", ms, frame_wh=(1280, 720))
        tm.record_perf_sample("ocr", 85.0)
        perf = tm.get_perf_summary()
        self.assertEqual(perf["frame_wh"], [1280, 720])
        self.assertEqual(perf["aspect"], "16:9")
        self.assertGreater(perf["capture_ms_p50"], 0.0)
        self.assertGreaterEqual(perf["capture_ms_p95"], perf["capture_ms_p50"])
        self.assertGreater(perf["ocr_ms_p50"], 0.0)

    def test_telemetry_scope_and_daily_quota_env_once(self) -> None:
        with tm.telemetry_scope() as bag:
            tm.record_task_metrics(casts=5, catches=4, empty=None)
            self.assertEqual(bag, {"casts": 5, "catches": 4})

        posted: list[tuple[str, bytes]] = []

        def _fake_post(url, body, version, client_id):
            posted.append((url, body))

        class _SyncThread:
            def __init__(self, target, args=(), **_kw):
                self._target = target
                self._args = args

            def start(self):
                self._target(*self._args)

        env = {
            "PI_MAAPETIT_COASTAL_SAMPLES": "1",
            "PI_MAAPETIT_DEV_MODE": "0",
            "PI_MAAPETIT_COASTAL_UPLOAD_URL": "https://diagnostics.maanikki.cn/maapetit-diagnostics/coastal-samples/upload",
            "PI_MAAPETIT_APP_VERSION": "0.1.12",
        }
        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "telemetry_quota.json"
            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(tm, "_post_event", side_effect=_fake_post),
                patch.object(tm.threading, "Thread", _SyncThread),
                patch.object(tm, "_ENV_SENT_DAY", None),
                patch.object(tm, "collect_environment_metadata", return_value={"hdr": False, "gfx": {"preset": 2, "res": [1920, 1080]}}),
            ):
                self.assertTrue(tm.emit_event("task_summary", {"action": "maapetit.fishing", "outcome": "completed"}, quota_path=qpath))
                self.assertFalse(tm.emit_event("invalid_kind", {"x": 1}, quota_path=qpath))
                self.assertTrue(tm.emit_env_profile_once(quota_path=qpath))
                # Second call same day must be skipped.
                self.assertFalse(tm.emit_env_profile_once(quota_path=qpath))
            self.assertEqual(len(posted), 2)


if __name__ == "__main__":
    unittest.main()
