"""Offline regression tests for catch-name OCR filtering and the fishing stats ledger."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

try:
    from tests._support import ensure_runtime_stubs
except ImportError:
    from _support import ensure_runtime_stubs

ensure_runtime_stubs()
import fish_rarity as fr_mod  # noqa: E402
import fishing_stats as fs_mod  # noqa: E402
import fishing_vision as fv_mod  # noqa: E402


@dataclass
class _FakeHit:
    text: str
    box: tuple[int, int, int, int]
    score: float


class _FakeRuntime:
    def __init__(self, responses: dict[tuple[int, int, int, int], list[_FakeHit]], live_frame=None):
        self.responses = responses
        self.live_frame = live_frame
        self.ocr_calls: list[tuple[int, int, int, int]] = []
        self.capture_calls = 0

    def ocr(self, *, roi=None, frame=None):
        del frame
        key = tuple(roi)
        self.ocr_calls.append(key)
        return list(self.responses.get(key, []))

    def capture(self):
        self.capture_calls += 1
        return self.live_frame


class CatchOcrFilteringTests(unittest.TestCase):
    def test_extract_catch_name_rejects_single_char_water_noise(self) -> None:
        for noisy in ("一", "二", "心", "福", "中", "1K", "CH", "00"):
            self.assertIsNone(fv_mod.extract_catch_name([noisy]))
        self.assertEqual(fv_mod.extract_catch_name(["红衫鱼"]), "红衫鱼")
        self.assertEqual(fv_mod.extract_catch_name(["沙丁鱼"]), "沙丁鱼")
        self.assertEqual(fv_mod.extract_catch_name(["花鳉 ×1"]), "花鳉")
        self.assertEqual(
            fv_mod.extract_catch_name(["钓到了「红鲤鱼」！"], dialogue_only=True),
            "红鲤鱼",
        )

    def test_filter_catch_ocr_hits_rejects_full_roi_fallback_and_low_score(self) -> None:
        roi = fv_mod.CATCH_TOAST_ROI
        hits = [
            _FakeHit(text="红衫鱼", box=(69, 400, 60, 23), score=0.999),
            _FakeHit(text="一", box=roi, score=0.95),  # full-ROI fallback box
            _FakeHit(text="沙丁鱼", box=(67, 401, 62, 22), score=0.45),  # low score
        ]
        filtered = fv_mod.filter_catch_ocr_hits(hits, roi=roi)
        self.assertEqual(filtered, ["红衫鱼"])

    def test_recognize_catch_name_uses_buffered_toast_without_live_capture(self) -> None:
        dummy_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        rt = _FakeRuntime(
            {
                fv_mod.CATCH_TOAST_ROI: [
                    _FakeHit(text="沙丁鱼", box=(67, 401, 62, 22), score=0.998),
                ],
            },
            live_frame=dummy_frame,
        )
        name = fv_mod.recognize_catch_name(rt, toast_frames=(dummy_frame,), live_fallback=True)
        self.assertEqual(name, "沙丁鱼")
        self.assertEqual(rt.capture_calls, 0)

    def test_recognize_catch_name_falls_back_to_stacked_roi(self) -> None:
        dummy_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        rt = _FakeRuntime(
            {
                fv_mod.CATCH_TOAST_ROI: [],
                fv_mod.CATCH_TOAST_STACK_ROI: [
                    _FakeHit(text="红衫鱼", box=(70, 342, 60, 22), score=0.995),
                ],
            },
        )
        name = fv_mod.recognize_catch_name(rt, toast_frames=(dummy_frame,), live_fallback=False)
        self.assertEqual(name, "红衫鱼")


class FishingStatsLedgerTests(unittest.TestCase):
    def test_live_upsert_and_totals_recomputation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tracker = fs_mod.FishingSessionTracker(
                "coastal",
                record_harvest=True,
                meta={"target_quality": "gold_priority"},
                root=root,
                min_flush_interval_s=0.0,
            )
            tracker.record_catch("红衫鱼", is_gold=False, casts=1, red_pauses=0)
            tracker.record_catch("沙丁鱼", is_gold=True, is_new=True, casts=2, red_pauses=2)
            tracker.record_catch(None, is_gold=False, casts=3, red_pauses=1)
            tracker.finish(
                status="completed",
                casts=4,
                eats=1,
                escaped=1,
                timeouts=0,
                meta={"turnarounds": 2},
            )

            path = fs_mod.stats_path(root)
            self.assertTrue(path.is_file())
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(doc["schema_version"], 1)
            self.assertEqual(len(doc["days"]), 1)

            day_doc = next(iter(doc["days"].values()))
            self.assertEqual(len(day_doc["sessions"]), 1)
            session = day_doc["sessions"][0]
            self.assertEqual(session["status"], "completed")
            self.assertEqual(session["casts"], 4)
            self.assertEqual(session["catches"], 3)
            self.assertEqual(session["gold_catches"], 1)
            self.assertEqual(session["new_catches"], 1)
            self.assertEqual(session["unidentified_catches"], 1)
            self.assertEqual(session["fish"], {"红衫鱼": 1, "沙丁鱼": 1})

            totals = doc["totals"]
            self.assertEqual(totals["total_catches"], 3)
            self.assertEqual(totals["total_gold_catches"], 1)
            self.assertEqual(totals["total_unidentified_catches"], 1)
            self.assertEqual(totals["fish"]["红衫鱼"]["count"], 1)
            self.assertEqual(totals["by_mode"]["coastal"]["catches"], 3)

    def test_empty_session_is_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tracker = fs_mod.FishingSessionTracker("assist", root=root)
            self.assertFalse(tracker.finish(status="completed", casts=0, catches=0))
            self.assertFalse(fs_mod.stats_path(root).exists())

    def test_purple_and_gold_fish_rarity_tracking_and_summary(self) -> None:
        from collections import Counter

        # Known species & OCR aliases resolve cleanly; ordinary species ignore false glare hints.
        self.assertEqual(fr_mod.resolve_fish_rarity("青衣鱼"), "gold")
        self.assertEqual(fr_mod.resolve_fish_rarity("月亮鱼"), "gold")
        self.assertEqual(fr_mod.resolve_fish_rarity("东星斑"), "purple")
        self.assertEqual(fr_mod.resolve_fish_rarity("赤紅"), "purple")
        self.assertEqual(fr_mod.resolve_fish_rarity("虎河豚"), "purple")
        self.assertIsNone(fr_mod.resolve_fish_rarity("沙丁鱼", observed_rarity="gold"))
        self.assertIsNone(fr_mod.resolve_fish_rarity("鮭鱼", observed_rarity="purple"))
        # Unknown future species honor runtime toast-badge rarity.
        self.assertEqual(fr_mod.resolve_fish_rarity("星海幻鲸", observed_rarity="gold"), "gold")
        self.assertEqual(fr_mod.resolve_fish_rarity("星海紫鳐", observed_rarity="purple"), "purple")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tracker = fs_mod.FishingSessionTracker(
                "coastal",
                record_harvest=True,
                root=root,
                min_flush_interval_s=0.0,
            )
            tracker.record_catch("沙丁鱼", rarity="normal", casts=1)
            tracker.record_catch("东星斑", rarity="purple", casts=2)
            tracker.record_catch("赤紅", casts=3)
            tracker.record_catch("青衣鱼", is_gold=True, rarity="gold", casts=4)
            tracker.record_catch("星海幻鲸", rarity="gold", casts=5)
            tracker.record_catch(None, rarity="purple", casts=6)
            tracker.finish(status="completed", casts=6)

            doc = json.loads(fs_mod.stats_path(root).read_text(encoding="utf-8"))
            day_doc = next(iter(doc["days"].values()))
            session = day_doc["sessions"][0]
            self.assertEqual(session["purple_catches"], 3)
            self.assertEqual(session["gold_rarity_catches"], 2)
            self.assertEqual(
                session["fish_rarity"],
                {"东星斑": "purple", "赤紅": "purple", "青衣鱼": "gold", "星海幻鲸": "gold"},
            )
            self.assertEqual(day_doc["summary"]["purple_catches"], 3)
            self.assertEqual(day_doc["summary"]["gold_rarity_catches"], 2)
            self.assertEqual(doc["totals"]["total_purple_catches"], 3)
            self.assertEqual(doc["totals"]["total_gold_rarity_catches"], 2)
            self.assertEqual(doc["totals"]["fish"]["青衣鱼"]["rarity"], "gold")
            self.assertEqual(doc["totals"]["fish"]["东星斑"]["rarity"], "purple")
            self.assertEqual(doc["totals"]["fish"]["星海幻鲸"]["rarity"], "gold")
            self.assertNotIn("rarity", doc["totals"]["fish"]["沙丁鱼"])

            summary = fv_mod.format_harvest_summary(
                Counter({"沙丁鱼": 5, "东星斑": 2, "青衣鱼": 1, "星海幻鲸": 1}),
                total_catches=9,
                fish_rarity=tracker.fish_rarity,
            )
            self.assertIn("青衣鱼[金] ×1", summary)
            self.assertIn("星海幻鲸[金] ×1", summary)
            self.assertIn("东星斑[紫] ×2", summary)
            self.assertIn("沙丁鱼 ×5", summary)
            self.assertLess(summary.index("青衣鱼[金]"), summary.index("东星斑[紫]"))
            self.assertLess(summary.index("东星斑[紫]"), summary.index("沙丁鱼"))

    def test_python_and_typescript_fish_rarity_catalogs_stay_in_sync(self) -> None:
        import re

        ts_path = Path(__file__).resolve().parents[1] / "client" / "src" / "utils" / "fishRarity.ts"
        ts_src = ts_path.read_text(encoding="utf-8")

        def _extract_set(const_name: str) -> set[str]:
            match = re.search(rf"const {const_name} = new Set<string>\(\[(.*?)\]\);", ts_src, re.S)
            self.assertIsNotNone(match, f"Missing {const_name} in fishRarity.ts")
            assert match is not None
            return set(re.findall(r"'([^']+)'", match.group(1)))

        self.assertEqual(_extract_set("GOLD_FISH_NAMES"), set(fr_mod.GOLD_FISH_NAMES))
        self.assertEqual(_extract_set("PURPLE_FISH_NAMES"), set(fr_mod.PURPLE_FISH_NAMES))
        self.assertEqual(_extract_set("NORMAL_FISH_NAMES"), set(fr_mod.NORMAL_FISH_NAMES))
        self.assertFalse(fr_mod.GOLD_FISH_NAMES & fr_mod.PURPLE_FISH_NAMES)
        self.assertFalse(fr_mod.GOLD_FISH_NAMES & fr_mod.NORMAL_FISH_NAMES)
        self.assertFalse(fr_mod.PURPLE_FISH_NAMES & fr_mod.NORMAL_FISH_NAMES)


if __name__ == "__main__":
    unittest.main()
