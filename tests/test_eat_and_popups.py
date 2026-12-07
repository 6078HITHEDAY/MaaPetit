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
    FOOD_SLOT_ROI,
    FOOD_Z_ROI,
    FoodStatus,
    FoodVision,
    LOW_STAMINA_STRIP_ROI,
    LOW_STAMINA_TOAST_CC_THRESHOLD,
    OVEREAT_BUBBLE_ROI,
    OVEREAT_CHOICE_ROI,
    VK_ESCAPE,
    VK_Z,
    dismiss_overeat_confirm,
    is_overeat_confirm_texts,
    perform_safe_eat,
)
from daily.exploration import (
    DEFAULT_DIALOGUE_CHOICE_BLACKLIST,
    match_dialogue_choice_blacklist,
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
        self.assertTrue(is_overeat_confirm_texts(["现在似乎还不是很饿，", "需要吃饭吗？"]))
        self.assertTrue(is_overeat_confirm_texts(["似乎还是很饱，", "即便再吃也无法增"]))
        self.assertTrue(is_overeat_confirm_texts(["角色还不是很饿，继续食用将无法完全恢复力气", "取消", "确认"]))
        self.assertTrue(is_overeat_confirm_texts(["当前饱食度已满，是否继续食用？"]))
        self.assertFalse(is_overeat_confirm_texts(["种星月卡每日福利", "点击任意处领取奖励"]))
        self.assertFalse(is_overeat_confirm_texts(["获得物品", "点击屏幕继续"]))

    def test_overeat_rois_cover_real_dialogue_bubble_and_choice_capsules(self) -> None:
        def _box_inside(inner: tuple[int, int, int, int], outer: tuple[int, int, int, int]) -> bool:
            ix, iy, iw, ih = inner
            ox, oy, ow, oh = outer
            return ix >= ox and iy >= oy and (ix + iw) <= (ox + ow) and (iy + ih) <= (oy + oh)

        # Real 1280x720 measurements from in-game overeat prompt screenshot:
        continue_pill = (862, 354, 125, 46)
        cancel_pill = (862, 410, 88, 47)
        bubble_text = (537, 574, 194, 58)
        self.assertTrue(_box_inside(continue_pill, OVEREAT_CHOICE_ROI))
        self.assertTrue(_box_inside(cancel_pill, OVEREAT_CHOICE_ROI))
        self.assertTrue(_box_inside(bubble_text, OVEREAT_BUBBLE_ROI))

    def test_dismiss_overeat_confirm_uses_choice_roi_and_clicks_cancel(self) -> None:
        continue_box = (862, 354, 125, 46)
        cancel_box = (862, 410, 88, 47)
        seen_rois: list[tuple[int, int, int, int]] = []

        class _RoiAwareRuntime(_FakeRuntime):
            def ocr(self, *, roi=None, frame=None):
                del frame
                seen_rois.append(tuple(roi))
                if tuple(roi) == OVEREAT_CHOICE_ROI:
                    return [
                        _FakeOCRHit("继续食用", box=continue_box),
                        _FakeOCRHit("取消", box=cancel_box),
                    ]
                if tuple(roi) == OVEREAT_BUBBLE_ROI:
                    return [_FakeOCRHit("现在似乎还不是很饿，需要吃饭吗？", box=(537, 574, 194, 58))]
                return []

        rt = _RoiAwareRuntime(frames=["prompt"], ocr_by_frame={})
        self.assertTrue(dismiss_overeat_confirm(rt, "prompt"))
        # Choice ROI alone suffices when `继续食用` + `取消` are both visible (1 OCR call).
        self.assertEqual(seen_rois, [OVEREAT_CHOICE_ROI])
        self.assertEqual(rt.clicked_boxes, [cancel_box])
        self.assertEqual(rt.keys, [])

    def test_dialogue_choice_blacklist_protects_continue_eating_option(self) -> None:
        matched = match_dialogue_choice_blacklist(
            ["继续食用", "取消"],
            DEFAULT_DIALOGUE_CHOICE_BLACKLIST,
        )
        self.assertEqual(matched, "继续食用")

    def test_dual_track_low_stamina_toast_triggers_eat_when_hunger_nonzero(self) -> None:
        fv = FoodVision()
        self.assertTrue(fv.ready)
        self.assertTrue(fv.toast_ready)
        self.assertIsNotNone(fv._z_tpl)
        self.assertIsNotNone(fv._empty_gray)
        self.assertIsNotNone(fv._no_stamina_gray)

        def _make_frame(*, with_toast: bool, configured_food: bool, pill_dark_bgr=(66, 72, 79)):
            frame = np.full((720, 1280, 3), (210, 222, 220), dtype=np.uint8)
            # Place either empty placeholder or a colorful dish inside FOOD_SLOT_ROI first,
            # then overlay the bottom-edge [Z] keycap inside FOOD_Z_ROI (matching real HUD layering).
            fx, fy, fw, fh = FOOD_SLOT_ROI
            if configured_food:
                frame[fy : fy + fh, fx : fx + fw] = (40, 180, 210)
            else:
                eh, ew = fv._empty_gray.shape[:2]
                empty_bgr = np.repeat(fv._empty_gray[:, :, None], 3, axis=2)
                frame[fy + 4 : fy + 4 + eh, fx + 4 : fx + 4 + ew] = empty_bgr
            zx, zy, _, _ = FOOD_Z_ROI
            zh, zw = fv._z_tpl.shape[:2]
            frame[zy + 4 : zy + 4 + zh, zx + 4 : zx + 4 + zw] = fv._z_tpl
            if with_toast:
                # Paint the top-center dark toast pill and paste the "没有力气" glyphs.
                frame[162:208, 410:872] = pill_dark_bgr
                th, tw = fv._no_stamina_gray.shape[:2]
                toast_bgr = np.repeat(fv._no_stamina_gray[:, :, None], 3, axis=2)
                frame[173 : 173 + th, 432 : 432 + tw] = toast_bgr
            return frame

        # Non-zero hunger + low-stamina toast + configured food -> triggers Track 2!
        st_pos = fv.inspect(_make_frame(with_toast=True, configured_food=True))
        self.assertTrue(st_pos.hud_visible)
        self.assertFalse(st_pos.hunger_zero)
        self.assertTrue(st_pos.low_stamina_toast)
        self.assertTrue(st_pos.food_configured)
        self.assertTrue(st_pos.should_eat)
        self.assertGreaterEqual(st_pos.toast_score, LOW_STAMINA_TOAST_CC_THRESHOLD)

        # Non-zero hunger + low-stamina toast + EMPTY food slot -> must NOT press Z!
        st_empty = fv.inspect(_make_frame(with_toast=True, configured_food=False))
        self.assertTrue(st_empty.hud_visible)
        self.assertTrue(st_empty.low_stamina_toast)
        self.assertFalse(st_empty.food_configured)
        self.assertFalse(st_empty.should_eat)

        # Dark toast pill WITHOUT "没有力气" text (e.g. another toast) -> rejected!
        other_toast = _make_frame(with_toast=False, configured_food=True)
        other_toast[162:208, 410:872] = (66, 72, 79)
        sx, sy, sw, sh = LOW_STAMINA_STRIP_ROI
        self.assertEqual(other_toast[sy : sy + sh, sx : sx + sw].shape[:2], (sh, sw))
        st_other = fv.inspect(other_toast)
        self.assertFalse(st_other.low_stamina_toast)
        self.assertFalse(st_other.should_eat)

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

    def test_dismiss_overeat_confirm_waits_for_delayed_cancel_capsule(self) -> None:
        cancel_box = (881, 418, 47, 29)
        rt = _FakeRuntime(
            frames=["choices_ready"],
            ocr_by_frame={
                "bubble_only": [_FakeOCRHit("似乎还是很饱，"), _FakeOCRHit("即便再吃也无法增")],
                "choices_ready": [
                    _FakeOCRHit("继续食用", box=(883, 364, 80, 24)),
                    _FakeOCRHit("取消", box=cancel_box),
                ],
            },
        )
        self.assertTrue(dismiss_overeat_confirm(rt, "bubble_only"))
        self.assertEqual(rt.clicked_boxes, [cancel_box])
        self.assertEqual(rt.keys, [])

    def test_perform_safe_eat_waits_for_idle_hud_and_accepts_full_hidden_z(self) -> None:
        # Reproduce the exact 03:26 / 05:46 race:
        # - `eating_flicker`: [Z] still visible, orange `0` momentarily flickers off while Tab is hidden.
        # - `idle_still_zero`: Tab returns ~30ms before orange `0` flips to full.
        # - `idle_full_hidden_z`: Tab is back, hunger is full, and game auto-hides the [Z] widget.
        rt = _FakeRuntime(
            frames=["eating_zero", "eating_flicker", "idle_still_zero", "idle_full_hidden_z"],
            ocr_by_frame={},
        )
        fv = _FakeFoodVision({
            "zero": (True, True, True),
            "eating_zero": (True, True, True),
            "eating_flicker": (True, False, True),
            "idle_still_zero": (True, True, True),
            "idle_full_hidden_z": (False, False, False),
        })
        idle_frames = {"idle_still_zero", "idle_full_hidden_z"}
        ok, eaten, latest = perform_safe_eat(
            rt,
            fv,
            "zero",
            max_attempts=2,
            settle_timeout_s=4.2,
            poll_interval_s=0.01,
            idle_hud_ready_fn=lambda f: str(f) in idle_frames,
        )
        self.assertTrue(ok)
        self.assertEqual(eaten, 1)
        self.assertEqual(latest, "idle_full_hidden_z")
        self.assertEqual(rt.keys, [VK_Z])

    def test_perform_safe_eat_recovers_after_overeat_cancel_when_full_hides_z_hud(self) -> None:
        cancel_box = (881, 418, 47, 29)
        rt = _FakeRuntime(
            frames=["modal", "modal_closing", "idle_full_hidden_z"],
            ocr_by_frame={
                "modal": [
                    _FakeOCRHit("似乎还是很饱，"),
                    _FakeOCRHit("继续食用", box=(883, 364, 80, 24)),
                    _FakeOCRHit("取消", box=cancel_box),
                ],
                "modal_closing": [],
                "idle_full_hidden_z": [],
            },
        )
        fv = _FakeFoodVision({
            "zero": (True, True, True),
            "modal": (False, False, False),
            "modal_closing": (False, False, False),
            "idle_full_hidden_z": (False, False, False),
        })
        ok, eaten, latest = perform_safe_eat(
            rt,
            fv,
            "zero",
            max_attempts=2,
            settle_timeout_s=4.2,
            poll_interval_s=0.01,
            idle_hud_ready_fn=lambda f: str(f) == "idle_full_hidden_z",
        )
        self.assertTrue(ok)
        self.assertEqual(eaten, 0)
        self.assertEqual(latest, "idle_full_hidden_z")
        self.assertEqual(rt.keys, [VK_Z])
        self.assertEqual(rt.clicked_boxes, [cancel_box])

    def test_perform_safe_eat_recovers_after_overeat_cancel_without_idle_hud_fn_when_z_autohides(self) -> None:
        cancel_box = (881, 418, 47, 29)
        rt = _FakeRuntime(
            frames=["modal", "idle_full_hidden_z"],
            ocr_by_frame={
                "modal": [
                    _FakeOCRHit("似乎还是很饱，"),
                    _FakeOCRHit("继续食用", box=(883, 364, 80, 24)),
                    _FakeOCRHit("取消", box=cancel_box),
                ],
                "idle_full_hidden_z": [],
            },
        )
        fv = _FakeFoodVision({
            "zero": (True, True, True),
            "modal": (False, False, False),
            "idle_full_hidden_z": (False, False, False),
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
        self.assertEqual(latest, "idle_full_hidden_z")
        self.assertEqual(rt.keys, [VK_Z])
        self.assertEqual(rt.clicked_boxes, [cancel_box])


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
