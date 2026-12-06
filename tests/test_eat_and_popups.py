"""Offline regression tests for safe auto-eating and AFK fishing blocking-popup recovery."""
from __future__ import annotations

from dataclasses import dataclass
import unittest

import numpy as np

try:
    from tests._support import ensure_paths
except ImportError:
    from _support import ensure_paths

ensure_paths()
from fishing_vision import (
    _matches_blocking_overlay_texts,
    dismiss_fishing_blocking_popup,
    ensure_fishing_rod_equipped,
)
from food_vision import (
    FoodStatus,
    VK_ESCAPE,
    VK_Z,
    dismiss_overeat_confirm,
    is_overeat_confirm_texts,
    perform_safe_eat,
)


@dataclass(frozen=True)
class _FakeOCRHit:
    text: str
    box: tuple[int, int, int, int] = (500, 420, 80, 32)


class _FakeRuntime:
    def __init__(self, frames: list[str], ocr_by_frame: dict[str, list[_FakeOCRHit]]):
        self._frames = list(frames)
        self._ocr_by_frame = ocr_by_frame
        self._idx = 0
        self.stopped = False
        self.keys: list[int] = []
        self.clicks: list[tuple[int, int]] = []
        self.clicked_boxes: list[tuple[int, int, int, int]] = []
        self.logs: list[str] = []

    def capture(self):
        if self._idx < len(self._frames):
            f = self._frames[self._idx]
            self._idx += 1
            return f
        return self._frames[-1]

    def sleep(self, _seconds: float) -> None:
        return None

    def press_key(self, target, *, post_delay: float = 0.0) -> bool:
        del post_delay
        self.keys.append(target)
        return True

    def click(self, x: int, y: int, *, post_delay: float = 0.0) -> bool:
        del post_delay
        self.clicks.append((x, y))
        return True

    def click_box(self, box, *, post_delay: float = 0.0) -> bool:
        del post_delay
        self.clicked_boxes.append(tuple(box))
        return True

    def ocr(self, *, roi=None, frame=None):
        del roi
        return list(self._ocr_by_frame.get(str(frame), ()))

    def find_text(self, patterns, *, roi=None, frame=None):
        del roi
        hits = self._ocr_by_frame.get(str(frame), ())
        for pat in (patterns if isinstance(patterns, (list, tuple)) else (patterns,)):
            for hit in hits:
                if pat in hit.text:
                    return hit
        return None

    def log(self, text: str, *, detail: bool = False) -> None:
        del detail
        self.logs.append(text)


class _FakeFoodVision:
    def __init__(self, state_map: dict[str, tuple[bool, bool, bool]]):
        self._state_map = state_map

    def is_hud_visible(self, frame) -> bool:
        return self._state_map.get(str(frame), (False, False, False))[0]

    def inspect(self, frame) -> FoodStatus:
        hud, zero, cfg = self._state_map.get(str(frame), (False, False, False))
        if not zero:
            return FoodStatus(False, False, False)
        return FoodStatus(hud_visible=hud, hunger_zero=True, food_configured=cfg)


class _FakeFishingVision:
    rod_action_ready = True
    tool_tab_ready = True

    def __init__(self, *, equipped_frames: set[str], tab_visible_frames: set[str]):
        self._equipped = equipped_frames
        self._tab = tab_visible_frames

    def is_fishing_rod_equipped(self, frame) -> bool:
        return str(frame) in self._equipped

    def is_fishing_rod_active(self, frame) -> bool:
        return False

    def is_tool_visible(self, frame) -> bool:
        return str(frame) in self._tab


class TestSafeEatingAndOvereatRecovery(unittest.TestCase):
    def test_overeat_confirm_text_matching(self) -> None:
        self.assertTrue(is_overeat_confirm_texts(["角色还不是很饿，继续食用将无法完全恢复力气", "取消", "确认"]))
        self.assertTrue(is_overeat_confirm_texts(["当前饱食度已满，是否继续食用？"]))
        self.assertFalse(is_overeat_confirm_texts(["种星月卡每日福利", "点击任意处领取奖励"]))
        self.assertFalse(is_overeat_confirm_texts(["获得物品", "点击屏幕继续"]))

    def test_perform_safe_eat_waits_for_slow_animation_without_double_z(self) -> None:
        # Hunger stays 0 for 3 polls while chewing (~1.5-2.0s), then updates to >0 on poll 4.
        rt = _FakeRuntime(
            frames=["zero", "zero", "zero", "full"],
            ocr_by_frame={},
        )
        fv = _FakeFoodVision({
            "zero": (True, True, True),
            "full": (True, False, True),
        })
        ok, eaten, latest = perform_safe_eat(
            rt,
            fv,
            "zero",
            max_attempts=2,
            settle_timeout_s=3.6,
            poll_interval_s=0.01,
        )
        self.assertTrue(ok)
        self.assertEqual(eaten, 1)
        self.assertEqual(latest, "full")
        # Must press Z exactly ONCE — no premature double-Z!
        self.assertEqual(rt.keys, [VK_Z])

    def test_perform_safe_eat_cancels_overeat_modal_and_stops_loop(self) -> None:
        cancel_box = (480, 460, 110, 38)
        rt = _FakeRuntime(
            frames=["modal", "full"],
            ocr_by_frame={
                "modal": [
                    _FakeOCRHit("现在还不是很饿，继续食用将无法恢复力气"),
                    _FakeOCRHit("取消", box=cancel_box),
                    _FakeOCRHit("确认", box=(680, 460, 110, 38)),
                ],
                "full": [],
            },
        )
        fv = _FakeFoodVision({
            "zero": (True, True, True),
            "modal": (False, False, False),
            "full": (True, False, True),
        })
        ok, eaten, latest = perform_safe_eat(
            rt,
            fv,
            "zero",
            max_attempts=2,
            settle_timeout_s=1.0,
            poll_interval_s=0.01,
        )
        self.assertTrue(ok)
        self.assertEqual(eaten, 0)
        self.assertEqual(latest, "full")
        self.assertEqual(rt.keys, [VK_Z])
        self.assertEqual(rt.clicked_boxes, [cancel_box])

    def test_dismiss_overeat_confirm_falls_back_to_escape(self) -> None:
        rt = _FakeRuntime(
            frames=["modal"],
            ocr_by_frame={
                "modal": [_FakeOCRHit("角色还不是很饿，无法完全恢复体力")],
            },
        )
        self.assertTrue(dismiss_overeat_confirm(rt, "modal"))
        self.assertEqual(rt.keys, [VK_ESCAPE])
        self.assertEqual(rt.clicked_boxes, [])


class TestMonthlyCardAndBlockingPopupRecovery(unittest.TestCase):
    def test_overlay_classifier_accepts_monthly_card_and_rejects_purchase(self) -> None:
        self.assertEqual(
            _matches_blocking_overlay_texts(["种星月卡每日福利", "有效期：28天", "点击任意处领取奖励"]),
            "monthly_card",
        )
        self.assertEqual(
            _matches_blocking_overlay_texts(["获得物品", "点击屏幕继续"]),
            "reward_overlay",
        )
        self.assertIsNone(
            _matches_blocking_overlay_texts(["种星月卡", "立即购买", "点击任意处继续"])
        )
        self.assertIsNone(
            _matches_blocking_overlay_texts(["确定退出游戏吗？"])
        )

    def test_ensure_fishing_rod_clears_monthly_card_then_reward_at_startup(self) -> None:
        rt = _FakeRuntime(
            frames=["reward", "hud_rod"],
            ocr_by_frame={
                "monthly_card": [
                    _FakeOCRHit("种星月卡每日福利"),
                    _FakeOCRHit("点击任意处领取奖励"),
                ],
                "reward": [
                    _FakeOCRHit("获得物品"),
                    _FakeOCRHit("点击屏幕继续"),
                ],
                "hud_rod": [],
            },
        )
        fv = _FakeFishingVision(
            equipped_frames={"hud_rod"},
            tab_visible_frames={"hud_rod"},
        )
        ok = ensure_fishing_rod_equipped(rt, adapter=object(), vision=fv, frame="monthly_card")
        self.assertTrue(ok)
        # Clicked twice: once to claim monthly card, once to dismiss 获得物品.
        self.assertEqual(len(rt.clicks), 2)

    def test_dismiss_fishing_blocking_popup_clears_overeat_dialog(self) -> None:
        cancel_box = (470, 455, 100, 36)
        rt = _FakeRuntime(
            frames=["hud_rod"],
            ocr_by_frame={
                "overeat": [
                    _FakeOCRHit("还不是很饿，继续食用将无法完全恢复力气"),
                    _FakeOCRHit("取消", box=cancel_box),
                ],
                "hud_rod": [],
            },
        )
        cleared, latest = dismiss_fishing_blocking_popup(rt, "overeat")
        self.assertTrue(cleared)
        self.assertEqual(latest, "hud_rod")
        self.assertEqual(rt.clicked_boxes, [cancel_box])


if __name__ == "__main__":
    unittest.main()
