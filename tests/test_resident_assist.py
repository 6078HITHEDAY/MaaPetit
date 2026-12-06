"""Offline unit tests for resident assist performance optimizations & Footprints/Encyclopedia auto-claim."""
from __future__ import annotations

import json
from types import SimpleNamespace
import unittest

import cv2
import numpy as np

try:
    from tests._support import ROOT, ensure_paths
except ImportError:
    from _support import ROOT, ensure_paths

ensure_paths()

from claim_assist import (
    CollectionAssistVision,
    ENCYCLOPEDIA_HEADER_ROI,
    ENCYCLOPEDIA_MAIN_BADGE_ROI,
    ENCYCLOPEDIA_RETURN_PT,
    ENCYCLOPEDIA_SCROLL_POST_DELAY,
    ENCYCLOPEDIA_SCROLL_PT,
    ENCYCLOPEDIA_SCROLL_WHEEL_DELTA,
    ENCYCLOPEDIA_SCROLL_WHEEL_STEPS,
    FOOTPRINTS_CARDS_ROI,
    FOOTPRINTS_HEADER_KEYWORDS,
    FOOTPRINTS_HEADER_ROI,
    FOOTPRINTS_SCROLL_DURATION_MS,
    FOOTPRINTS_SCROLL_END,
    FOOTPRINTS_SCROLL_END_HOLD_MS,
    FOOTPRINTS_SCROLL_POST_DELAY,
    FOOTPRINTS_SCROLL_PT,
    FOOTPRINTS_SCROLL_START,
    FOOTPRINTS_SCROLL_WHEEL_DELTA,
    FOOTPRINTS_SCROLL_WHEEL_STEPS,
    FOOTPRINTS_SIDEBAR_ROI,
    claim_encyclopedia_category_page,
    claim_encyclopedia_collection_value_page,
    claim_footprints_current_page,
    encyclopedia_main_target,
    is_encyclopedia_main_header,
    is_encyclopedia_value_header,
)
from navigation.controller import scroll_controller, swipe_controller
from scheduling import PeriodicSchedule
from tongs_vision import BugNetVision, TongsVision, extract_yellow_catch_candidates


def _paste_rgba(canvas: np.ndarray, rgba: np.ndarray, x: int, y: int) -> None:
    h, w = rgba.shape[:2]
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    bgr = rgba[:, :, :3].astype(np.float32)
    dst = canvas[y : y + h, x : x + w].astype(np.float32)
    canvas[y : y + h, x : x + w] = np.clip(bgr * alpha + dst * (1.0 - alpha), 0, 255).astype(np.uint8)


class TestResidentAssistSchedulingAndPerf(unittest.TestCase):
    def test_periodic_schedule_coalesces_nearby_deadlines(self) -> None:
        sched = PeriodicSchedule(
            {"fast": 0.10, "med": 0.20, "slow": 0.60},
            {"fast": 0.50, "med": 0.50, "slow": 1.00},
            now=0.0,
        )
        # Initial tick: all due at t=0.
        self.assertEqual(set(sched.due(0.0, coalesce_window=0.035)), {"fast", "med", "slow"})
        for name in ("fast", "med", "slow"):
            sched.checked(name, 0.0, acted=False)

        # Before earliest deadline (0.10): must never fire early even with coalesce_window.
        self.assertEqual(sched.due(0.08, coalesce_window=0.035), [])

        # Simulate slight drift on med (deadline 0.12) when fast is due at 0.10:
        sched.next_check["med"] = 0.125
        due = set(sched.due(0.10, coalesce_window=0.035))
        self.assertEqual(due, {"fast", "med"})
        # Coalesced check advances beyond its original deadline cleanly.
        sched.checked("fast", 0.10, acted=False)
        sched.checked("med", 0.10, acted=False)
        self.assertAlmostEqual(sched.next_check["fast"], 0.20, places=6)
        self.assertAlmostEqual(sched.next_check["med"], 0.20, places=6)

    def test_shared_yellow_candidates_detect_tongs_and_bug_net(self) -> None:
        tongs = TongsVision()
        bug = BugNetVision()
        if not tongs.ready or not bug.ready:
            self.skipTest("tongs/bug templates missing")

        # Dark blue frame -> zero yellow candidates -> zero masked matchTemplate work.
        blank = np.full((720, 1280, 3), (90, 50, 20), dtype=np.uint8)
        self.assertEqual(extract_yellow_catch_candidates(blank), [])
        self.assertIsNone(tongs.detect(blank, candidates=[]))
        self.assertIsNone(bug.detect(blank, candidates=[]))

        # Paste real tongs catch icon inside CATCH_SEARCH_ROI.
        tpl_dir = ROOT / "resource" / "image" / "exploration"
        tongs_rgba = cv2.imdecode(
            np.fromfile(str(tpl_dir / "tongs_catch_icon.png"), dtype=np.uint8),
            cv2.IMREAD_UNCHANGED,
        )
        frame = np.full((720, 1280, 3), (110, 90, 75), dtype=np.uint8)
        _paste_rgba(frame, tongs_rgba, 620, 280)
        cands = extract_yellow_catch_candidates(frame)
        self.assertTrue(len(cands) >= 1)
        hit = tongs.detect(frame, candidates=cands)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertGreaterEqual(hit.icon_score, 0.82)
        # Cross-tool icon must stay rejected.
        self.assertIsNone(bug.detect(frame, candidates=cands))


class TestResidentCollectionClaimAssist(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.vision = CollectionAssistVision()

    def test_gift_badge_pre_screen_for_footprints_and_encyclopedia(self) -> None:
        if not self.vision.ready:
            self.skipTest("gift_badge template missing")
        tpl = self.vision.badge_template
        assert tpl is not None
        th, tw = tpl.shape[:2]

        # Blank frame: zero cues.
        blank = np.full((720, 1280, 3), (60, 70, 80), dtype=np.uint8)
        badges_blank = self.vision.scan_gift_badges(blank)
        self.assertEqual(badges_blank, [])
        self.assertFalse(self.vision.has_footprints_cue(blank, badges=badges_blank))
        self.assertFalse(self.vision.has_encyclopedia_cue(blank, badges=badges_blank))

        # Paste gift badge into Footprints sidebar ROI.
        fp_frame = blank.copy()
        sx, sy = FOOTPRINTS_SIDEBAR_ROI[0] + 20, FOOTPRINTS_SIDEBAR_ROI[1] + 50
        fp_frame[sy : sy + th, sx : sx + tw] = tpl
        fp_badges = self.vision.scan_gift_badges(fp_frame)
        self.assertTrue(len(fp_badges) >= 1)
        self.assertTrue(self.vision.has_footprints_cue(fp_frame, badges=fp_badges))

        # Paste gift badge near Encyclopedia "植物" (584, 238) top-right corner.
        enc_frame = blank.copy()
        ex, ey = 615, 200
        enc_frame[ey : ey + th, ex : ex + tw] = tpl
        enc_badges = self.vision.scan_gift_badges(enc_frame)
        self.assertTrue(len(enc_badges) >= 1)
        self.assertTrue(self.vision.has_encyclopedia_cue(enc_frame, badges=enc_badges))
        name, tx, ty = encyclopedia_main_target(ex + tw // 2, ey + th // 2)
        self.assertEqual(name, "植物")
        self.assertEqual((tx, ty), (584, 238))

    def test_resident_footprints_claims_visible_cards_without_closing_page(self) -> None:
        blank = np.full((720, 1280, 3), (50, 50, 50), dtype=np.uint8)
        clicks: list[tuple[int, int]] = []
        remaining_cards = [2]

        class _FakeRuntime:
            stopped = False

            def log(self, _msg, **_kw):
                pass

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del frame, exact
                if roi == FOOTPRINTS_HEADER_ROI and keywords == FOOTPRINTS_HEADER_KEYWORDS:
                    return SimpleNamespace(text="足迹手册", box=(40, 20, 120, 40))
                if roi == FOOTPRINTS_CARDS_ROI and keywords == "领取" and remaining_cards[0] > 0:
                    return SimpleNamespace(text="领取", box=(900, 240, 80, 36))
                return None

        def _click(x: int, y: int, _delay: float) -> bool:
            clicks.append((x, y))
            if 900 <= x <= 980 and 240 <= y <= 276 and remaining_cards[0] > 0:
                remaining_cards[0] -= 1
            return True

        perm, daily = claim_footprints_current_page(
            _FakeRuntime(),
            None,
            resident_mode=True,
            capture_fn=lambda: blank,
            click_fn=_click,
            swipe_fn=lambda *_a: True,
            sleep_fn=lambda _s: True,
            is_stopped=lambda: False,
        )
        self.assertEqual(perm, 2)
        self.assertEqual(daily, 0)
        # Never clicked the top-right close X (1222, 40).
        self.assertNotIn((1222, 40), clicks)

    def test_resident_encyclopedia_category_stays_on_page(self) -> None:
        if not self.vision.ready:
            self.skipTest("gift_badge template missing")
        tpl = self.vision.badge_template
        assert tpl is not None
        th, tw = tpl.shape[:2]

        # Build an expanded milestone bar frame with 1 orange gift badge on the bar.
        frame_with_badge = np.full((720, 1280, 3), (40, 45, 50), dtype=np.uint8)
        bx, by = 520, 628
        frame_with_badge[by : by + th, bx : bx + tw] = tpl
        frame_clean = np.full((720, 1280, 3), (40, 45, 50), dtype=np.uint8)

        clicks: list[tuple[int, int]] = []
        claimed_flag = [False]

        class _FakeRuntime:
            stopped = False

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del keywords, roi, frame, exact
                return None

        def _capture():
            return frame_clean if claimed_flag[0] else frame_with_badge

        def _click(x: int, y: int, _delay: float) -> bool:
            clicks.append((x, y))
            if 480 <= x <= 530 and 630 <= y <= 680:
                claimed_flag[0] = True
            return True

        got = claim_encyclopedia_category_page(
            _FakeRuntime(),
            tpl,
            return_to_main=False,
            capture_fn=_capture,
            click_fn=_click,
            swipe_fn=lambda *_a: True,
            is_stopped=lambda: False,
        )
        self.assertEqual(got, 1)
        # Must NOT click top-right return arrow when running in category resident mode.
        self.assertNotIn(ENCYCLOPEDIA_RETURN_PT, clicks)

    def test_encyclopedia_skips_unbadged_capsule_and_switches_directly_to_badged_second_tab(self) -> None:
        if not self.vision.ready:
            self.skipTest("gift_badge template missing")
        tpl = self.vision.badge_template
        assert tpl is not None
        th, tw = tpl.shape[:2]

        # Tab 1 active (no badge on bottom-left capsule, bright light cream page -> bar collapsed),
        # Tab 2 carries an orange gift badge in ENCYCLOPEDIA_TOP_PILL_ROI.
        tab1_frame = np.full((720, 1280, 3), (225, 240, 235), dtype=np.uint8)
        tab2_bx, tab2_by = 650, 16
        tab1_frame[tab2_by : tab2_by + th, tab2_bx : tab2_bx + tw] = tpl

        # Tab 2 after clicking: bottom-left capsule carries an orange gift badge.
        tab2_collapsed = np.full((720, 1280, 3), (225, 240, 235), dtype=np.uint8)
        cap_bx, cap_by = 250, 620
        tab2_collapsed[cap_by : cap_by + th, cap_bx : cap_bx + tw] = tpl

        # Tab 2 after expanding bottom bar (dark brown strip at y=640..688, x=380..1160) with 1 milestone badge.
        tab2_expanded = np.full((720, 1280, 3), (225, 240, 235), dtype=np.uint8)
        tab2_expanded[640:688, 380:1160] = (35, 45, 55)
        bar_bx, bar_by = 520, 628
        tab2_expanded[bar_by : bar_by + th, bar_bx : bar_bx + tw] = tpl

        # Tab 2 after claiming milestone: expanded dark bar, zero badges remaining.
        tab2_done = np.full((720, 1280, 3), (225, 240, 235), dtype=np.uint8)
        tab2_done[640:688, 380:1160] = (35, 45, 55)

        stage = ["tab1"]
        clicks: list[tuple[int, int]] = []

        class _FakeRuntime:
            stopped = False

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del frame, exact
                if keywords == "收集度":
                    return SimpleNamespace(text="水生生物收集度", box=(90, 635, 160, 40))
                return None

        def _capture():
            return {
                "tab1": tab1_frame,
                "tab2_collapsed": tab2_collapsed,
                "tab2_expanded": tab2_expanded,
                "tab2_done": tab2_done,
            }[stage[0]]

        def _click(x: int, y: int, _delay: float) -> bool:
            clicks.append((x, y))
            if stage[0] == "tab1" and 620 <= x <= 670 and 30 <= y <= 65:
                stage[0] = "tab2_collapsed"
            elif stage[0] == "tab2_collapsed" and 140 <= x <= 220 and 630 <= y <= 680:
                stage[0] = "tab2_expanded"
            elif stage[0] == "tab2_expanded" and 480 <= x <= 530 and 630 <= y <= 680:
                stage[0] = "tab2_done"
            return True

        got = claim_encyclopedia_category_page(
            _FakeRuntime(),
            tpl,
            return_to_main=False,
            capture_fn=_capture,
            click_fn=_click,
            swipe_fn=lambda *_a: True,
            is_stopped=lambda: False,
        )
        self.assertEqual(got, 1)
        # First click MUST switch straight to Tab 2 without needlessly expanding Tab 1's empty capsule.
        self.assertEqual(len(clicks), 3)
        self.assertTrue(620 <= clicks[0][0] <= 670 and 30 <= clicks[0][1] <= 65, f"unexpected first click: {clicks}")
        self.assertEqual(clicks[1], (180, 656))
        self.assertTrue(480 <= clicks[2][0] <= 530 and 630 <= clicks[2][1] <= 680)

    def test_collection_value_page_distinguishes_header_skips_claimed_and_returns_to_main(self) -> None:
        blank = np.full((720, 1280, 3), (200, 180, 110), dtype=np.uint8)
        state = ["value_claimable"]
        clicks: list[tuple[int, int]] = []

        class _FakeRuntime:
            stopped = False

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del frame
                if roi == ENCYCLOPEDIA_HEADER_ROI:
                    text = "万象收藏" if state[0] == "main" else "万象收藏值"
                    kws = (keywords,) if isinstance(keywords, str) else keywords
                    for kw in kws:
                        if (text == kw) if exact else (kw in text):
                            return SimpleNamespace(text=text, box=(70, 22, 130, 32))
                    return None
                if state[0] == "value_claimable":
                    # One claimable button ("领取") alongside already-claimed ("已领取").
                    if isinstance(keywords, tuple) and "领取" in keywords:
                        return SimpleNamespace(text="领取", box=(590, 540, 100, 44))
                elif state[0] == "value_done":
                    # Only "已领取" remains -> exact=True must NOT match!
                    if not exact and isinstance(keywords, tuple) and "领取" in keywords:
                        return SimpleNamespace(text="已领取", box=(590, 540, 100, 44))
                return None

        rt = _FakeRuntime()
        self.assertFalse(is_encyclopedia_main_header(rt, blank))
        self.assertTrue(is_encyclopedia_value_header(rt, blank))

        def _click(x: int, y: int, _delay: float) -> bool:
            clicks.append((x, y))
            if state[0] == "value_claimable" and 590 <= x <= 690 and 540 <= y <= 584:
                state[0] = "value_done"
            elif state[0] == "value_done" and (x, y) == ENCYCLOPEDIA_RETURN_PT:
                state[0] = "main"
            return True

        got = claim_encyclopedia_collection_value_page(
            rt,
            None,
            return_to_main=True,
            capture_fn=lambda: blank,
            click_fn=_click,
            is_stopped=lambda: False,
        )
        self.assertEqual(got, 1)
        self.assertEqual(state[0], "main")
        self.assertEqual(clicks[-1], ENCYCLOPEDIA_RETURN_PT)
        self.assertTrue(is_encyclopedia_main_header(rt, blank))

    def test_footprints_and_encyclopedia_options_wired(self) -> None:
        exp_opts = json.loads((ROOT / "tasks" / "Exploration.json").read_text(encoding="utf-8"))
        exp_pipe = json.loads((ROOT / "resource" / "pipeline" / "exploration.json").read_text(encoding="utf-8"))
        for opt_key, node_key in (
            ("AssistFootprints", "MaaPetit_Assist_Footprints"),
            ("AssistEncyclopedia", "MaaPetit_Assist_Encyclopedia"),
        ):
            self.assertIn(opt_key, exp_opts["option"])
            self.assertEqual(exp_opts["option"][opt_key]["default_case"], "No")
            self.assertIn(node_key, exp_pipe)
            self.assertEqual(exp_pipe[node_key]["custom_action_param"], {"value": False})

    def test_swipe_controller_fast_ease_out_and_end_hold_suppresses_scrollrect_inertia(self) -> None:
        import math

        clock = [0.0]
        events: list[tuple[str, float, int | None, int | None]] = []

        class _FakeJob:
            def __init__(self, succeeded: bool = True):
                self.succeeded = succeeded

            def wait(self):
                return self

        class _FakeController:
            def post_touch_down(self, x: int, y: int, contact: int = 0):
                del contact
                events.append(("down", clock[0], x, y))
                return _FakeJob(True)

            def post_touch_move(self, x: int, y: int, contact: int = 0):
                del contact
                events.append(("move", clock[0], x, y))
                return _FakeJob(True)

            def post_touch_up(self, contact: int = 0):
                del contact
                events.append(("up", clock[0], None, None))
                return _FakeJob(True)

            def post_swipe(self, *_a):
                raise AssertionError("inertia-free drag should use touch_down/move/up with end_hold")

        def _sleep(sec: float) -> bool:
            clock[0] += max(0.0, float(sec))
            return True

        ok = swipe_controller(
            _FakeController(),
            FOOTPRINTS_SCROLL_START,
            FOOTPRINTS_SCROLL_END,
            duration_ms=FOOTPRINTS_SCROLL_DURATION_MS,
            end_hold_ms=FOOTPRINTS_SCROLL_END_HOLD_MS,
            now_fn=lambda: clock[0],
            sleep_fn=_sleep,
        )
        self.assertTrue(ok)
        self.assertEqual(events[0][0], "move")  # hover start point before press
        self.assertEqual(events[1][0], "down")
        self.assertEqual((events[1][2], events[1][3]), FOOTPRINTS_SCROLL_START)
        self.assertEqual(events[-1][0], "up")

        down_t = events[1][1]
        drag_moves = [ev for ev in events if ev[0] == "move" and ev[1] > down_t]
        self.assertGreaterEqual(len(drag_moves), 6)
        self.assertEqual((drag_moves[-1][2], drag_moves[-1][3]), FOOTPRINTS_SCROLL_END)

        # Drag finishes rapidly (~duration_ms + priming) and holds stationary for >= end_hold_ms before up.
        last_move_t = drag_moves[-1][1]
        up_t = events[-1][1]
        self.assertLessEqual(last_move_t - down_t, 0.22)
        self.assertGreaterEqual(up_t - last_move_t, (FOOTPRINTS_SCROLL_END_HOLD_MS - 10) / 1000.0)

        # Simulate Unity ScrollRect velocity integration (m_Velocity = Lerp(v, v_new, dt*10), decel=0.135) at 60 FPS.
        dt = 1.0 / 60.0
        sim_t = down_t
        ptr_y = float(FOOTPRINTS_SCROLL_START[1])
        dragging = False
        anchor_y = ptr_y
        content = 0.0
        prev_content = 0.0
        vel = 0.0
        ev_idx = 1
        while sim_t < up_t:
            sim_t += dt
            while ev_idx + 1 < len(events) and events[ev_idx + 1][1] <= sim_t:
                ev_idx += 1
                if events[ev_idx][3] is not None:
                    ptr_y = float(events[ev_idx][3])
            if not dragging and abs(ptr_y - FOOTPRINTS_SCROLL_START[1]) >= 10.0:
                dragging = True
                anchor_y = ptr_y
            if dragging:
                content = ptr_y - anchor_y
                new_vel = (content - prev_content) / dt
                vel += (new_vel - vel) * min(1.0, dt * 10.0)
                prev_content = content
        post_release_drift = abs(vel) / (-math.log(0.135))
        # Must scroll nearly the full requested distance while keeping inertial drift minimal (< 25 px).
        self.assertGreaterEqual(abs(content), 260.0)
        self.assertLess(post_release_drift, 25.0)

    def test_swipe_controller_releases_via_fallback_without_refocus_on_focus_loss(self) -> None:
        clock = [0.0]
        focused = [True]
        up_calls: list[str] = []

        class _FakeJob:
            succeeded = True

            def wait(self):
                return self

        class _FakeController:
            def __init__(self) -> None:
                self.moves = 0

            def post_touch_down(self, x: int, y: int, contact: int = 0):
                del x, y, contact
                return _FakeJob()

            def post_touch_move(self, x: int, y: int, contact: int = 0):
                del x, y, contact
                self.moves += 1
                if self.moves >= 4:
                    focused[0] = False
                return _FakeJob()

            def post_touch_up(self, contact: int = 0):
                del contact
                up_calls.append("controller_up")
                return _FakeJob()

        def _sleep(sec: float) -> bool:
            clock[0] += max(0.0, float(sec))
            return True

        ok = swipe_controller(
            _FakeController(),
            FOOTPRINTS_SCROLL_START,
            FOOTPRINTS_SCROLL_END,
            duration_ms=FOOTPRINTS_SCROLL_DURATION_MS,
            end_hold_ms=FOOTPRINTS_SCROLL_END_HOLD_MS,
            ready=lambda: focused[0],
            now_fn=lambda: clock[0],
            sleep_fn=_sleep,
            release_fallback=lambda: up_calls.append("fallback_up"),
        )
        self.assertFalse(ok)
        self.assertEqual(up_calls, ["fallback_up"])

    def test_scroll_controller_hovers_viewport_and_sends_stepped_wheel_ticks(self) -> None:
        calls: list[tuple[str, int, int]] = []

        class _FakeJob:
            succeeded = True

            def wait(self):
                return self

        class _FakeController:
            def post_touch_move(self, x: int, y: int, contact: int = 0):
                del contact
                calls.append(("move", x, y))
                return _FakeJob()

            def post_scroll(self, dx: int, dy: int):
                calls.append(("scroll", dx, dy))
                return _FakeJob()

        ok = scroll_controller(
            _FakeController(),
            FOOTPRINTS_SCROLL_PT[0],
            FOOTPRINTS_SCROLL_PT[1],
            0,
            FOOTPRINTS_SCROLL_WHEEL_DELTA,
            steps=FOOTPRINTS_SCROLL_WHEEL_STEPS,
            sleep_fn=lambda _s: True,
        )
        self.assertTrue(ok)
        self.assertEqual(calls[0], ("move", FOOTPRINTS_SCROLL_PT[0], FOOTPRINTS_SCROLL_PT[1]))
        self.assertEqual(
            calls[1:],
            [("scroll", 0, FOOTPRINTS_SCROLL_WHEEL_DELTA)] * FOOTPRINTS_SCROLL_WHEEL_STEPS,
        )

    def test_footprints_prefers_wheel_scroll_and_falls_back_to_fast_swipe(self) -> None:
        if not self.vision.ready:
            self.skipTest("gift_badge template missing")
        tpl = self.vision.badge_template
        assert tpl is not None
        th, tw = tpl.shape[:2]

        # Frame with a sidebar badge and no visible 领取 / jump button -> triggers Footprints scroll.
        frame = np.full((720, 1280, 3), (50, 55, 60), dtype=np.uint8)
        sx, sy = FOOTPRINTS_SIDEBAR_ROI[0] + 20, FOOTPRINTS_SIDEBAR_ROI[1] + 80
        frame[sy : sy + th, sx : sx + tw] = tpl
        scrolls: list[tuple[int, int, int, int, float]] = []
        swipes: list[tuple[int, int, int, int, int, float]] = []

        class _FakeRuntime:
            stopped = False

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del frame, exact
                if roi == FOOTPRINTS_HEADER_ROI and keywords == FOOTPRINTS_HEADER_KEYWORDS:
                    return SimpleNamespace(text="足迹手册", box=(40, 20, 120, 40))
                return None

        # Case 1: wheel scroll succeeds -> swipe fallback is never invoked.
        claim_footprints_current_page(
            _FakeRuntime(),
            tpl,
            resident_mode=True,
            max_rounds=3,
            capture_fn=lambda: frame,
            click_fn=lambda *_a: True,
            scroll_fn=lambda x, y, dy, st, delay: (scrolls.append((x, y, dy, st, delay)), True)[1],
            swipe_fn=lambda x1, y1, x2, y2, dur, delay: (swipes.append((x1, y1, x2, y2, dur, delay)), True)[1],
            sleep_fn=lambda _s: True,
            is_stopped=lambda: False,
        )
        self.assertGreaterEqual(len(scrolls), 1)
        self.assertEqual(
            scrolls[0],
            (
                FOOTPRINTS_SCROLL_PT[0],
                FOOTPRINTS_SCROLL_PT[1],
                FOOTPRINTS_SCROLL_WHEEL_DELTA,
                FOOTPRINTS_SCROLL_WHEEL_STEPS,
                FOOTPRINTS_SCROLL_POST_DELAY,
            ),
        )
        self.assertEqual(swipes, [])

        # Case 2: wheel scroll returns False -> falls back to fast upward drag.
        claim_footprints_current_page(
            _FakeRuntime(),
            tpl,
            resident_mode=True,
            max_rounds=3,
            capture_fn=lambda: frame,
            click_fn=lambda *_a: True,
            scroll_fn=lambda *_a: False,
            swipe_fn=lambda x1, y1, x2, y2, dur, delay: (swipes.append((x1, y1, x2, y2, dur, delay)), True)[1],
            sleep_fn=lambda _s: True,
            is_stopped=lambda: False,
        )
        self.assertGreaterEqual(len(swipes), 1)
        self.assertEqual(
            swipes[0],
            (
                FOOTPRINTS_SCROLL_START[0],
                FOOTPRINTS_SCROLL_START[1],
                FOOTPRINTS_SCROLL_END[0],
                FOOTPRINTS_SCROLL_END[1],
                FOOTPRINTS_SCROLL_DURATION_MS,
                FOOTPRINTS_SCROLL_POST_DELAY,
            ),
        )

    def test_encyclopedia_scrolls_long_grid_to_bottom_and_claims_left_column_card(self) -> None:
        if not self.vision.ready:
            self.skipTest("gift_badge template missing")
        tpl = self.vision.badge_template
        assert tpl is not None
        th, tw = tpl.shape[:2]

        # Build a 7-page scrollable grid (e.g. 服饰 -> 套装 1/37) where:
        # - Active selected sub-tab (x ~= 430) carries an orange gift badge in ENCYCLOPEDIA_TOP_PILL_ROI.
        # - Pages 0..5 have distinct grid content (changing on every scroll) and no unoccluded badges.
        # - Page 6 (beyond old scroll_steps < 4 cap) brings a left-column card badge (x=236, y=360) into view.
        def _make_page(idx: int, *, show_top_badge: bool = True, show_left_card_badge: bool = False) -> np.ndarray:
            img = np.full((720, 1280, 3), (225, 240, 235), dtype=np.uint8)
            # Active selected yellow tab circle at x=416..444, y=45..63 (BGR bright yellow).
            img[45:63, 416:444] = (60, 220, 245)
            if show_top_badge:
                # Top-tab badge center at (448, 28) -> tab_x = 430.
                img[18 : 18 + th, 438 : 438 + tw] = tpl
            # Distinct page stripe inside ENCYCLOPEDIA_SCROLL_DIFF_ROI so frame_changed detects each scroll.
            stripe_y = 140 + (idx % 6) * 65
            img[stripe_y : stripe_y + 45, 100:1150] = (170 + (idx * 11) % 60, 190, 200)
            if show_left_card_badge:
                # Left-column card top-right gift badge (Col 1, x ~= 246, y ~= 370).
                img[360 : 360 + th, 236 : 236 + tw] = tpl
            return img

        page_idx = [0]
        claimed_card = [False]
        clicks: list[tuple[int, int]] = []
        scrolls: list[tuple[int, int, int, int, float]] = []
        swipes: list[tuple[int, int, int, int, int, float]] = []

        class _FakeRuntime:
            stopped = False

            def find_text(self, keywords, *, roi=None, frame=None, exact=False):
                del keywords, roi, frame, exact
                return None

        def _capture():
            if claimed_card[0]:
                return _make_page(page_idx[0], show_top_badge=False, show_left_card_badge=False)
            return _make_page(page_idx[0], show_top_badge=True, show_left_card_badge=(page_idx[0] >= 6))

        def _scroll(x: int, y: int, dy: int, st: int, delay: float) -> bool:
            scrolls.append((x, y, dy, st, delay))
            page_idx[0] = min(6, page_idx[0] + 1)
            return True

        def _click(x: int, y: int, _delay: float) -> bool:
            clicks.append((x, y))
            if page_idx[0] >= 6 and 210 <= x <= 255 and 360 <= y <= 410:
                claimed_card[0] = True
            return True

        got = claim_encyclopedia_category_page(
            _FakeRuntime(),
            tpl,
            return_to_main=False,
            capture_fn=_capture,
            click_fn=_click,
            scroll_fn=_scroll,
            swipe_fn=lambda *a: (swipes.append(a), True)[1],
            is_stopped=lambda: False,
        )
        self.assertEqual(got, 1)
        self.assertEqual(len(scrolls), 6)
        self.assertEqual(
            scrolls[0],
            (
                ENCYCLOPEDIA_SCROLL_PT[0],
                ENCYCLOPEDIA_SCROLL_PT[1],
                ENCYCLOPEDIA_SCROLL_WHEEL_DELTA,
                ENCYCLOPEDIA_SCROLL_WHEEL_STEPS,
                ENCYCLOPEDIA_SCROLL_POST_DELAY,
            ),
        )
        self.assertEqual(swipes, [])
        self.assertEqual(len(clicks), 1)
        # Must click safely inside Col-1 card (NOT clamped to x >= 1080!).
        self.assertTrue(210 <= clicks[0][0] <= 255 and 360 <= clicks[0][1] <= 410, f"unexpected click: {clicks}")

        # Verify early termination once bottom is reached and content stops changing.
        scrolls_stuck: list[tuple[int, int, int, int, float]] = []
        static_page = _make_page(6, show_top_badge=True, show_left_card_badge=False)
        got_stuck = claim_encyclopedia_category_page(
            _FakeRuntime(),
            tpl,
            return_to_main=False,
            capture_fn=lambda: static_page,
            click_fn=lambda *_a: True,
            scroll_fn=lambda *a: (scrolls_stuck.append(a), True)[1],
            swipe_fn=lambda *_a: True,
            is_stopped=lambda: False,
        )
        self.assertEqual(got_stuck, 0)
        self.assertEqual(len(scrolls_stuck), 1)


if __name__ == "__main__":
    unittest.main()
