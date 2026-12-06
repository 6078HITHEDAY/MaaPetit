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

    def test_bazaar_spot_stats_records_cancels_and_gold_without_breaking_signature(self):
        from collections import Counter
        from types import SimpleNamespace
        import numpy as np
        import action.bazaar_bridge_fishing as bf_mod
        import coastal_vision as cv_mod

        action = bf_mod.BazaarBridgeFishingAction()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        rt = SimpleNamespace(
            stopped=False,
            controller=object(),
            capture=lambda: frame,
            sleep=lambda _s: None,
            log=lambda *a, **kw: None,
            find_text=lambda *a, **kw: None,
            press_key=lambda *a, **kw: None,
        )
        adapter = SimpleNamespace(check=lambda: None, release=lambda: None)
        coastal = SimpleNamespace(reticle_ready=True)
        fvision = SimpleNamespace(tool_tab_ready=False, is_tool_visible=lambda _f: True)
        detector = SimpleNamespace(detect=lambda _f: None)
        food_v = SimpleNamespace(ready=False)
        sampler = SimpleNamespace(
            maybe_capture_lighting_shift=lambda _f: None,
            submit=lambda *a, **kw: None,
        )
        fish1 = cv_mod.FishShadow(
            cx=640.0,
            cy=260.0,
            area_px=600,
            peak_contrast=24.0,
            box=(620, 240, 40, 40),
            dist_to_player=140.0,
            is_gold=False,
            source="primary",
        )
        fish2 = cv_mod.FishShadow(
            cx=520.0,
            cy=260.0,
            area_px=600,
            peak_contrast=24.0,
            box=(500, 240, 40, 40),
            dist_to_player=160.0,
            is_gold=True,
            source="gold",
        )
        aim_seq = iter([
            cv_mod.AimResult("cancelled", frame, cancel_reason="no_reticle"),
            cv_mod.AimResult("hit_cast", frame, drop_xy=(520, 260)),
        ])
        fish_calls = iter([[fish1], [fish2], []])
        stats: Counter[str] = Counter()
        with (
            patch.object(bf_mod, "detect_bazaar_canal_fish", side_effect=lambda *a, **kw: next(fish_calls, [])),
            patch.object(bf_mod, "aim_and_cast_reticle", side_effect=lambda *a, **kw: next(aim_seq)),
            patch.object(action, "_finish_cast_and_reel", return_value=("caught", 0)),
            patch.object(action, "_pitch_to_top_down", return_value=None),
            patch.object(action, "_ensure_stamina", return_value=(True, 0, frame)),
        ):
            status, c_add, cast_add, eat_add = action._fish_current_spot(
                rt,
                adapter,
                coastal,
                fvision,
                detector,
                food_v,
                sampler,
                side="north",
                spot_label="测试点位",
                max_catches=10,
                catches=0,
                casts=0,
                bite_timeout=10.0,
                reel_timeout=10.0,
                auto_eat=False,
                record_harvest=False,
                avoid_competition=False,
                harvest_counts=Counter(),
                stats=stats,
            )
        self.assertEqual((status, c_add, cast_add, eat_add), ("done", 1, 1, 0))
        self.assertEqual(stats["aim_cancels"], 1)
        self.assertEqual(stats["cancel:no_reticle"], 1)
        self.assertEqual(stats["gold_catches"], 1)

    def test_silent_helper_actions_never_emit_task_summary(self):
        import registration as reg_mod

        for helper_action in (
            "LogMessageAction",
            "InspectUIAction",
            "PressConfiguredKeyAction",
            "maapetit.daily_config",
            "maapetit.feature_settings",
            "maapetit.game_key",
        ):
            self.assertIn(helper_action, reg_mod._TELEMETRY_SILENT_ACTIONS)
        self.assertNotIn("maapetit.coastal_fishing", reg_mod._TELEMETRY_SILENT_ACTIONS)
        self.assertNotIn("maapetit.bazaar_bridge_fishing", reg_mod._TELEMETRY_SILENT_ACTIONS)
        self.assertNotIn("maapetit.fishing", reg_mod._TELEMETRY_SILENT_ACTIONS)

    def test_daily_quotas_reset_on_app_version_change_preserving_client_id(self) -> None:
        import datetime
        import json
        import coastal_samples as cs

        today = datetime.date.today().isoformat()
        legacy_cid = "a1b2c3d4e5f6"

        with tempfile.TemporaryDirectory() as td:
            tq_path = Path(td) / "telemetry_quota.json"
            sq_path = Path(td) / "coastal_sample_quota.json"

            # Legacy v0.1.12 quota files (no "version" key) already exhausted today.
            tq_path.write_text(
                json.dumps({"date": today, "count": tm.DAILY_EVENT_LIMIT, "env_sent": True, "client_id": legacy_cid}),
                encoding="utf-8",
            )
            sq_path.write_text(
                json.dumps({"date": today, "count": cs.DAILY_SAMPLE_LIMIT, "client_id": legacy_cid}),
                encoding="utf-8",
            )

            # Upgrading to 0.1.13 resets both quotas immediately while keeping client_id.
            cid_t = tm._reserve_telemetry_slot(is_env_profile=True, path=tq_path, version="0.1.13")
            cid_s = cs._reserve_daily_slot(path=sq_path, version="0.1.13")
            self.assertEqual(cid_t, legacy_cid)
            self.assertEqual(cid_s, legacy_cid)

            # Same version on the same day keeps counting and enforces env_sent + daily cap.
            self.assertIsNone(tm._reserve_telemetry_slot(is_env_profile=True, path=tq_path, version="0.1.13"))
            for _ in range(tm.DAILY_EVENT_LIMIT - 1):
                self.assertEqual(tm._reserve_telemetry_slot(path=tq_path, version="0.1.13"), legacy_cid)
            self.assertIsNone(tm._reserve_telemetry_slot(path=tq_path, version="0.1.13"))

            for _ in range(cs.DAILY_SAMPLE_LIMIT - 1):
                self.assertEqual(cs._reserve_daily_slot(path=sq_path, version="0.1.13"), legacy_cid)
            self.assertIsNone(cs._reserve_daily_slot(path=sq_path, version="0.1.13"))

            # Upgrading again to 0.1.14 resets both quotas again and still preserves client_id.
            self.assertEqual(tm._reserve_telemetry_slot(is_env_profile=True, path=tq_path, version="0.1.14"), legacy_cid)
            self.assertEqual(cs._reserve_daily_slot(path=sq_path, version="0.1.14"), legacy_cid)

            tq_saved = json.loads(tq_path.read_text(encoding="utf-8"))
            sq_saved = json.loads(sq_path.read_text(encoding="utf-8"))
            self.assertEqual((tq_saved["version"], tq_saved["count"], tq_saved["client_id"]), ("0.1.14", 1, legacy_cid))
            self.assertEqual((sq_saved["version"], sq_saved["count"], sq_saved["client_id"]), ("0.1.14", 1, legacy_cid))

    def test_emit_env_profile_once_reemits_after_version_bump(self) -> None:
        posted: list[str] = []

        def _fake_post(url, body, version, client_id):
            posted.append(version)

        class _SyncThread:
            def __init__(self, target, args=(), **_kw):
                self._target = target
                self._args = args

            def start(self):
                self._target(*self._args)

        base_env = {
            "PI_MAAPETIT_COASTAL_SAMPLES": "1",
            "PI_MAAPETIT_DEV_MODE": "0",
            "PI_MAAPETIT_COASTAL_UPLOAD_URL": "https://diagnostics.maanikki.cn/maapetit-diagnostics/coastal-samples/upload",
        }
        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "telemetry_quota.json"
            with (
                patch.object(tm, "_post_event", side_effect=_fake_post),
                patch.object(tm.threading, "Thread", _SyncThread),
                patch.object(tm, "_ENV_SENT_DAY", None),
                patch.object(tm, "_ENV_SENT_VERSION", None),
                patch.object(tm, "collect_environment_metadata", return_value={"hdr": False}),
            ):
                with patch.dict(os.environ, {**base_env, "PI_MAAPETIT_APP_VERSION": "0.1.12"}, clear=False):
                    self.assertTrue(tm.emit_env_profile_once(quota_path=qpath))
                    self.assertFalse(tm.emit_env_profile_once(quota_path=qpath))
                with patch.dict(os.environ, {**base_env, "PI_MAAPETIT_APP_VERSION": "0.1.13"}, clear=False):
                    self.assertTrue(tm.emit_env_profile_once(quota_path=qpath))
                    self.assertFalse(tm.emit_env_profile_once(quota_path=qpath))
        self.assertEqual(posted, ["0.1.12", "0.1.13"])


if __name__ == "__main__":
    unittest.main()
