"""Offline regression tests for resident auto-pickup snowball & blacklist/whitelist filtering."""
from __future__ import annotations

import unittest

import numpy as np

try:
    from tests._support import ensure_runtime_stubs
except ImportError:
    from _support import ensure_runtime_stubs

ensure_runtime_stubs()
from daily.exploration import (  # noqa: E402
    DEFAULT_PICKUP_BLACKLIST,
    PickupDetector,
    parse_pickup_keywords,
)


class TestPickupFilter(unittest.TestCase):
    def test_parse_pickup_keywords_delimiters_and_dedup(self) -> None:
        parsed = parse_pickup_keywords("拾取雪球, 采集木头、拾取雪球； 拔草  收获")
        self.assertEqual(parsed, ("拾取雪球", "采集木头", "拔草", "收获"))
        self.assertEqual(parse_pickup_keywords(""), ())
        self.assertEqual(parse_pickup_keywords(None), ())

    def test_default_blocks_snowball_and_npc_dialogue(self) -> None:
        detector = PickupDetector(blacklist=DEFAULT_PICKUP_BLACKLIST)
        self.assertTrue(detector.is_blacklisted("拾取雪球"))
        self.assertTrue(detector.is_blacklisted("拾取 · 雪球"))
        self.assertFalse(detector.is_whitelisted("拾取雪球"))
        self.assertFalse(detector.is_whitelisted("对话"))
        self.assertFalse(detector.is_whitelisted("交谈"))
        self.assertFalse(detector.is_whitelisted("查看"))

        self.assertTrue(detector.is_whitelisted("拾取"))
        self.assertTrue(detector.is_whitelisted("拾取贝壳"))
        self.assertTrue(detector.is_whitelisted("采集"))
        self.assertTrue(detector.is_whitelisted("收获番茄"))

    def test_blacklist_overrides_whitelist(self) -> None:
        detector = PickupDetector(
            blacklist="拾取雪球, 摸鱼",
            extra_whitelist="摸鱼, 敲钟",
        )
        self.assertTrue(detector.is_whitelisted("敲钟"))
        self.assertFalse(detector.is_whitelisted("摸鱼"))
        self.assertFalse(detector.is_whitelisted("拾取雪球"))

    def test_interact_f_template_is_background_invariant_on_snow_and_dark_scenes(self) -> None:
        detector = PickupDetector(blacklist=DEFAULT_PICKUP_BLACKLIST)
        self.assertIsNotNone(detector._f_tpl)
        self.assertIsNotNone(detector._pickup_tpl)
        f_tpl = detector._f_tpl
        p_tpl = detector._pickup_tpl
        # Every pixel of interact_f.png must be pure charcoal keycap or cream "F" (no green grass rim).
        g_minus_r = f_tpl[:, :, 1].astype(np.int16) - f_tpl[:, :, 2].astype(np.int16)
        self.assertLessEqual(int(g_minus_r.max()), 5)

        for bg_bgr in ((215, 225, 222), (51, 136, 72), (22, 24, 34), (250, 250, 250)):
            canvas = np.full((720, 1280, 3), bg_bgr, dtype=np.uint8)
            canvas[437 : 437 + f_tpl.shape[0], 842 : 842 + f_tpl.shape[1]] = f_tpl
            canvas[428 : 428 + p_tpl.shape[0], 881 : 881 + p_tpl.shape[1]] = p_tpl
            hit = detector.detect(canvas)
            self.assertIsNotNone(hit, f"expected pickup hit on background {bg_bgr}")
            self.assertEqual(hit.label, "拾取")


if __name__ == "__main__":
    unittest.main()
