"""Offline unit tests for resident cooking assist vision (`agent/cooking_vision.py`)."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

import cv2
import numpy as np

try:
    from tests._support import ROOT, ensure_paths
except ImportError:
    from _support import ROOT, ensure_paths

ensure_paths()
from action.cooking import run_auto_cook_loop
from cooking_vision import (
    CookingVision,
    SLOT_SWATCH_GOLD_BGR,
    SLOT_SWATCH_NORMAL_BGR,
    SLOT_SWATCH_PURPLE_BGR,
)


def _paste_rgba(canvas: np.ndarray, rgba: np.ndarray, x: int, y: int) -> None:
    h, w = rgba.shape[:2]
    alpha = (rgba[:, :, 3:4].astype(np.float32) / 255.0)
    bgr = rgba[:, :, :3].astype(np.float32)
    dst = canvas[y : y + h, x : x + w].astype(np.float32)
    canvas[y : y + h, x : x + w] = np.clip(bgr * alpha + dst * (1.0 - alpha), 0, 255).astype(np.uint8)


def _draw_slot(canvas: np.ndarray, cx: int, cy: int, bg_bgr: tuple[int, int, int]) -> None:
    """Draw a synthetic right-column circular ingredient slot with cream rim and colored interior."""
    cv2.circle(canvas, (cx, cy), 36, (230, 244, 246), -1)
    cv2.circle(canvas, (cx, cy), 31, bg_bgr, -1)
    # Paint an arbitrary colorful icon in the center + top-right swap + bottom-right count badge.
    cv2.circle(canvas, (cx, cy), 17, (190, 110, 40), -1)
    cv2.circle(canvas, (cx + 22, cy - 22), 10, (55, 58, 60), -1)
    cv2.rectangle(canvas, (cx + 4, cy + 16), (cx + 36, cy + 34), (242, 244, 238), -1)


def _draw_hq_modal(canvas: np.ndarray, title_bgr: np.ndarray, cancel_bgr: np.ndarray) -> None:
    """Draw a synthetic high-quality ingredient confirmation modal."""
    canvas[:] = (40, 42, 44)
    cv2.rectangle(canvas, (224, 128), (1058, 194), (61, 65, 67), -1)
    cv2.rectangle(canvas, (224, 194), (1058, 624), (212, 234, 236), -1)
    cv2.rectangle(canvas, (424, 563), (634, 613), (42, 46, 53), -1)
    cv2.rectangle(canvas, (648, 563), (858, 613), (42, 46, 53), -1)
    th, tw = title_bgr.shape[:2]
    canvas[132 : 132 + th, 456 : 456 + tw] = title_bgr
    ch, cw = cancel_bgr.shape[:2]
    canvas[568 : 568 + ch, 430 : 430 + cw] = cancel_bgr


class _FakeAutoCookRuntime:
    """Deterministic offline runtime double for `run_auto_cook_loop` state-machine tests."""

    def __init__(self, frames: list[np.ndarray]):
        self._frames = list(frames)
        self._idx = 0
        self.stopped = False
        self.clicks: list[tuple[int, int]] = []
        self.keys: list[int] = []
        self.logs: list[str] = []

    def capture(self) -> np.ndarray:
        frame = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return frame

    def click(self, x: int, y: int, *, post_delay: float = 0.0) -> bool:
        del post_delay
        self.clicks.append((int(x), int(y)))
        return True

    def press_key(self, target, *, post_delay: float = 0.0) -> bool:
        del post_delay
        self.keys.append(int(target))
        return True

    def sleep(self, seconds: float) -> None:
        del seconds

    def log(self, text: str, *, detail: bool = False, ui_text=None) -> None:
        del detail, ui_text
        self.logs.append(text)


class TestCookingVision(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.vision = CookingVision()
        cls.tpl_dir = ROOT / "resource" / "image" / "exploration"
        cls.esc_rgba = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_skip_esc.png"), dtype=np.uint8),
            cv2.IMREAD_UNCHANGED,
        )
        cls.ico_rgba = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_skip_icon.png"), dtype=np.uint8),
            cv2.IMREAD_UNCHANGED,
        )
        cls.title_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_reward_title.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        cls.cont_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_reward_continue.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        cls.showcase_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_showcase_leaves.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        cls.start_btn_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_start_btn.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        cls.hq_title_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_hq_title.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        cls.hq_cancel_bgr = cv2.imdecode(
            np.fromfile(str(cls.tpl_dir / "cook_hq_cancel.png"), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )

    def test_templates_loaded_and_ready(self) -> None:
        self.assertTrue(self.vision.skip_ready)
        self.assertTrue(self.vision.reward_ready)
        self.assertTrue(self.vision.showcase_ready)
        self.assertTrue(self.vision.ready)
        self.assertTrue(self.vision.auto_cook_ready)

    def test_skip_detection_across_backgrounds(self) -> None:
        for bg_bgr in ((250, 250, 250), (15, 20, 28), (50, 110, 230), (45, 130, 65)):
            frame = np.full((720, 1280, 3), bg_bgr, dtype=np.uint8)
            _paste_rgba(frame, self.esc_rgba, 1127, 31)
            _paste_rgba(frame, self.ico_rgba, 1229, 30)
            hit = self.vision.detect(frame)
            self.assertIsNotNone(hit, f"expected skip hit over bg={bg_bgr}")
            assert hit is not None
            self.assertEqual(hit.kind, "skip")
            self.assertTrue(1165 <= hit.click_point[0] <= 1235)
            self.assertTrue(28 <= hit.click_point[1] <= 55)

    def test_skip_rejects_misaligned_or_single_element(self) -> None:
        # Esc badge alone without ⏭ icon must not trigger.
        frame = np.full((720, 1280, 3), (180, 130, 90), dtype=np.uint8)
        _paste_rgba(frame, self.esc_rgba, 1127, 31)
        self.assertIsNone(self.vision.detect(frame))

        # Misaligned vertical offset must not trigger.
        _paste_rgba(frame, self.ico_rgba, 1229, 50)
        self.assertIsNone(self.vision.detect(frame))

    def test_reward_detection_with_sparkle_and_faded_prompt(self) -> None:
        frame = np.full((720, 1280, 3), (55, 78, 84), dtype=np.uint8)
        th, tw = self.title_bgr.shape[:2]
        ch, cw = self.cont_bgr.shape[:2]
        frame[158 : 158 + th, 615 : 615 + tw] = self.title_bgr
        # Simulate dimmed breathing opacity (~40%) on `点击屏幕继续`.
        bg_patch = frame[649 : 649 + ch, 590 : 590 + cw].astype(np.float32)
        faded = np.clip(bg_patch * 0.60 + self.cont_bgr.astype(np.float32) * 0.40, 0, 255).astype(np.uint8)
        frame[649 : 649 + ch, 590 : 590 + cw] = faded
        # Simulate a bright golden sparkle overlapping the middle character ('物').
        cv2.circle(frame, (654, 173), 9, (220, 250, 255), -1)

        hit = self.vision.detect(frame)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit.kind, "reward")
        self.assertTrue(625 <= hit.click_point[0] <= 660)
        self.assertTrue(648 <= hit.click_point[1] <= 672)
        # Disarmed reward detection must stay quiet outside the post-cutscene window.
        self.assertIsNone(self.vision.detect(frame, allow_reward=False))

    def test_reward_rejects_monochrome_title_or_missing_continue(self) -> None:
        # Title without `点击屏幕继续` must not trigger.
        frame = np.full((720, 1280, 3), (55, 78, 84), dtype=np.uint8)
        th, tw = self.title_bgr.shape[:2]
        ch, cw = self.cont_bgr.shape[:2]
        frame[158 : 158 + th, 615 : 615 + tw] = self.title_bgr
        self.assertIsNone(self.vision.detect(frame))

        # Grayscale (non-gold) title + continue must not trigger.
        gray_title = cv2.cvtColor(cv2.cvtColor(self.title_bgr, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        frame[158 : 158 + th, 615 : 615 + tw] = gray_title
        frame[649 : 649 + ch, 590 : 590 + cw] = self.cont_bgr
        self.assertIsNone(self.vision.detect(frame))

    def test_showcase_detection_and_disarm_gate(self) -> None:
        frame = np.full((720, 1280, 3), (95, 110, 130), dtype=np.uint8)
        sh, sw = self.showcase_bgr.shape[:2]
        frame[676 : 676 + sh, 0:sw] = self.showcase_bgr
        hit = self.vision.detect(frame, allow_reward=False, allow_showcase=True)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit.kind, "showcase")
        self.assertIsNone(self.vision.detect(frame, allow_reward=False, allow_showcase=False))

    def test_blank_and_invalid_frames_safe(self) -> None:
        self.assertIsNone(self.vision.detect(None))
        self.assertIsNone(self.vision.detect(np.zeros((100, 100, 3), dtype=np.uint8)))
        self.assertIsNone(self.vision.detect(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.assertIsNone(self.vision.detect(np.full((720, 1280, 3), 255, dtype=np.uint8)))

    def test_assist_cooking_option_and_pipeline_wired(self) -> None:
        tasks = json.loads((ROOT / "tasks" / "Exploration.json").read_text(encoding="utf-8-sig"))
        pipeline = json.loads((ROOT / "resource" / "pipeline" / "exploration.json").read_text(encoding="utf-8-sig"))
        self.assertIn("AssistCooking", tasks["option"])
        self.assertIn("MaaPetit_Assist_Cooking", pipeline)
        self.assertEqual(tasks["option"]["AssistCooking"]["default_case"], "No")

    def _make_main_screen(
        self,
        slot_colors: list[tuple[int, int, int]],
        *,
        enabled: bool = True,
        y_positions: list[int] | None = None,
    ) -> np.ndarray:
        frame = np.full((720, 1280, 3), (120, 130, 140), dtype=np.uint8)
        btn = self.start_btn_bgr.copy()
        if not enabled:
            gray = cv2.cvtColor(btn, cv2.COLOR_BGR2GRAY)
            btn = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        bh, bw = btn.shape[:2]
        frame[647 : 647 + bh, 1052 : 1052 + bw] = btn
        ys = y_positions if y_positions is not None else [322 + 93 * i for i in range(len(slot_colors))]
        for cy, color in zip(ys, slot_colors):
            _draw_slot(frame, 1206, cy, color)
        return frame

    def _make_skip_screen(self) -> np.ndarray:
        frame = np.full((720, 1280, 3), (60, 80, 100), dtype=np.uint8)
        _paste_rgba(frame, self.esc_rgba, 1127, 31)
        _paste_rgba(frame, self.ico_rgba, 1229, 30)
        return frame

    def _make_reward_screen(self) -> np.ndarray:
        frame = np.full((720, 1280, 3), (55, 78, 84), dtype=np.uint8)
        th, tw = self.title_bgr.shape[:2]
        ch, cw = self.cont_bgr.shape[:2]
        frame[158 : 158 + th, 615 : 615 + tw] = self.title_bgr
        frame[649 : 649 + ch, 590 : 590 + cw] = self.cont_bgr
        return frame

    def test_cook_start_button_active_vs_disabled(self) -> None:
        normal_bgr = tuple(int(c) for c in SLOT_SWATCH_NORMAL_BGR)
        active = self._make_main_screen([normal_bgr, normal_bgr], enabled=True)
        hit = self.vision.detect_cook_button(active)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertTrue(hit.enabled)
        self.assertTrue(1100 <= hit.click_point[0] <= 1185)
        self.assertTrue(650 <= hit.click_point[1] <= 685)

        disabled = self._make_main_screen([normal_bgr, normal_bgr], enabled=False)
        hit_dis = self.vision.detect_cook_button(disabled)
        self.assertIsNotNone(hit_dis)
        assert hit_dis is not None
        self.assertFalse(hit_dis.enabled)

    def test_slot_rarity_inspection_fail_closed_for_2_and_3_slots(self) -> None:
        normal_bgr = tuple(int(c) for c in SLOT_SWATCH_NORMAL_BGR)
        purple_bgr = tuple(int(c) for c in SLOT_SWATCH_PURPLE_BGR)
        gold_bgr = tuple(int(c) for c in SLOT_SWATCH_GOLD_BGR)

        rep_2n = self.vision.inspect_slots(self._make_main_screen([normal_bgr, normal_bgr]))
        self.assertTrue(rep_2n.safe_normal_only)
        self.assertEqual([s.rarity for s in rep_2n.slots], ["normal", "normal"])

        rep_3n = self.vision.inspect_slots(
            self._make_main_screen([normal_bgr, normal_bgr, normal_bgr], y_positions=[276, 369, 462])
        )
        self.assertTrue(rep_3n.safe_normal_only)
        self.assertEqual([s.rarity for s in rep_3n.slots], ["normal", "normal", "normal"])

        rep_np = self.vision.inspect_slots(self._make_main_screen([normal_bgr, purple_bgr]))
        self.assertFalse(rep_np.safe_normal_only)
        self.assertEqual(rep_np.blocked_reason, "purple_slot")
        self.assertEqual([s.rarity for s in rep_np.slots], ["normal", "purple"])

        rep_ng = self.vision.inspect_slots(self._make_main_screen([gold_bgr, normal_bgr]))
        self.assertFalse(rep_ng.safe_normal_only)
        self.assertEqual(rep_ng.blocked_reason, "gold_slot")

        rep_unk = self.vision.inspect_slots(self._make_main_screen([normal_bgr, (80, 180, 80)]))
        self.assertFalse(rep_unk.safe_normal_only)
        self.assertEqual(rep_unk.blocked_reason, "unknown_slot")

        rep_none = self.vision.inspect_slots(self._make_main_screen([]))
        self.assertFalse(rep_none.safe_normal_only)
        self.assertEqual(rep_none.blocked_reason, "no_slots")

    def test_high_quality_warning_modal_detection(self) -> None:
        modal = np.zeros((720, 1280, 3), dtype=np.uint8)
        _draw_hq_modal(modal, self.hq_title_bgr, self.hq_cancel_bgr)
        hit = self.vision.detect_high_quality_warning(modal)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertTrue(hit.structural_match)
        self.assertGreaterEqual(hit.title_score, 0.95)
        self.assertGreaterEqual(hit.cancel_score, 0.95)
        self.assertTrue(510 <= hit.cancel_point[0] <= 550)
        self.assertTrue(570 <= hit.cancel_point[1] <= 605)

        # Normal cooking main screen must never trigger HQ warning even with structural fallback enabled.
        normal_bgr = tuple(int(c) for c in SLOT_SWATCH_NORMAL_BGR)
        main_frame = self._make_main_screen([normal_bgr, normal_bgr])
        self.assertIsNone(self.vision.detect_high_quality_warning(main_frame, allow_structural_fallback=True))

    def test_auto_cook_loop_cooks_normal_then_halts_on_purple_slot(self) -> None:
        normal_bgr = tuple(int(c) for c in SLOT_SWATCH_NORMAL_BGR)
        purple_bgr = tuple(int(c) for c in SLOT_SWATCH_PURPLE_BGR)
        f_normal = self._make_main_screen([normal_bgr, normal_bgr])
        f_purple = self._make_main_screen([normal_bgr, purple_bgr])
        f_skip = self._make_skip_screen()
        f_reward = self._make_reward_screen()

        # Pre-flight + 2 settled normal frames -> click -> skip -> reward -> back to purple main -> halt.
        rt = _FakeAutoCookRuntime([f_normal, f_normal, f_normal, f_skip, f_reward, f_purple, f_purple])
        res = run_auto_cook_loop(
            rt,
            self.vision,
            settle_sec=0.0,
            double_check_sec=0.0,
            poll_sec=0.0,
        )
        self.assertTrue(res.succeeded)
        self.assertEqual(res.rounds, 1)
        self.assertEqual(res.stop_reason, "purple_slot")
        self.assertEqual(len(rt.clicks), 1)
        self.assertGreaterEqual(res.esc_presses, 1)

    def test_auto_cook_loop_cancels_hq_warning_modal_and_stops(self) -> None:
        normal_bgr = tuple(int(c) for c in SLOT_SWATCH_NORMAL_BGR)
        f_normal = self._make_main_screen([normal_bgr, normal_bgr])
        f_modal = np.zeros((720, 1280, 3), dtype=np.uint8)
        _draw_hq_modal(f_modal, self.hq_title_bgr, self.hq_cancel_bgr)

        # Even if slots looked normal (e.g. mixed normal+purple stack), modal net catches it & clicks Cancel.
        rt = _FakeAutoCookRuntime([f_normal, f_normal, f_normal, f_modal, f_normal])
        res = run_auto_cook_loop(
            rt,
            self.vision,
            settle_sec=0.0,
            double_check_sec=0.0,
            poll_sec=0.0,
        )
        self.assertTrue(res.succeeded)
        self.assertEqual(res.rounds, 0)
        self.assertEqual(res.stop_reason, "hq_warning_modal")
        self.assertEqual(res.hq_cancels, 1)
        self.assertEqual(len(rt.clicks), 2)
        # First click: Start Cook button; Second click: Cancel button on left side of modal.
        self.assertGreater(rt.clicks[0][0], 1050)
        self.assertTrue(500 <= rt.clicks[1][0] <= 560)
        self.assertTrue(565 <= rt.clicks[1][1] <= 610)
        self.assertEqual(rt.keys, [])

    def test_auto_cook_task_config_and_pipeline_wired(self) -> None:
        interface = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))
        cooking_cfg = json.loads((ROOT / "tasks" / "Cooking.json").read_text(encoding="utf-8-sig"))
        common = json.loads((ROOT / "resource" / "pipeline" / "common.json").read_text(encoding="utf-8-sig"))

        self.assertIn("tasks/Cooking.json", interface["import"])
        task_names = [t["name"] for t in cooking_cfg["task"]]
        self.assertIn("auto_cook", task_names)
        self.assertIn("AutoCook_MaxRounds", cooking_cfg["option"])
        self.assertIn("MaaPetit_AutoCook", common)
        self.assertEqual(common["MaaPetit_AutoCook"]["custom_action"], "maapetit.auto_cook")


if __name__ == "__main__":
    unittest.main()
