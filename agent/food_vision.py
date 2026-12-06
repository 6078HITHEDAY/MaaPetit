"""Shared ultra-fast (<0.2ms, zero-OCR) hunger & quick-eat food detector for 《星布谷地》.

Kept in a registration-free module so both stationary fishing (`action/fishing.py`)
and resident exploration assist (`daily/exploration.py`) can share it without
re-importing `@agent_action`.

Calibrated from 1280x720 《星布谷地》 screenshots:
- Bottom-right `[Z]` food button:
  - `[Z]` keycap pill at `FOOD_Z_ROI = (1072, 588, 42, 34)`
  - Hunger value `"0"` (bright orange, single hollow digit) at `HUNGER_ZERO_ROI = (1006, 560, 38, 32)`
  - Center icon at `FOOD_SLOT_ROI = (1066, 554, 52, 46)`:
    - Unconfigured slot shows the white crossed spoon-and-fork placeholder (`food_empty.png`)
      -> `food_configured = False`, pressing `Z` does nothing so we must NOT press it.
    - Configured slot shows the equipped dish icon + count -> `food_configured = True`,
      pressing `Z` eats one item and restores hunger.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from daily.runtime import RESOURCE
from task_control import task_time


VK_Z = ord("Z")
VK_ESCAPE = 27

FOOD_Z_ROI = (1072, 588, 42, 34)
HUNGER_ZERO_ROI = (1006, 560, 38, 32)
FOOD_SLOT_ROI = (1066, 554, 52, 46)
# Calibrated from real 1280x720 《星布谷地》 overeat prompt screenshot:
# - Cream dialogue bubble: "现在似乎还不是很饿，需要吃饭吗？" at (537, 574, 194, 58)
# - Right-side choice capsules: "继续食用" (862, 354, 125, 46) & "取消" (862, 410, 88, 47)
OVEREAT_BUBBLE_ROI = (360, 535, 560, 145)
OVEREAT_CHOICE_ROI = (820, 260, 420, 250)
OVEREAT_CANCEL_KEYWORDS = ("取消",)
OVEREAT_CONTINUE_KEYWORDS = ("继续食用", "确定食用", "确认食用")
OVEREAT_CONFIRM_KEYWORDS = (
    "还不是很饿",
    "不是很饿",
    "需要吃饭吗",
    "无法恢复",
    "无法完全恢复",
    "不会恢复",
    "溢出",
    "继续食用",
    "确定食用",
    "是否食用",
    "确认食用",
    "饱食度已满",
    "体力已满",
    "力气已满",
)

EAT_SETTLE_TIMEOUT_S = 3.6
EAT_POLL_INTERVAL_S = 0.45

Z_KEY_CC_THRESHOLD = 0.80
Z_KEY_SQ_THRESHOLD = 0.78
ZERO_MASK_CC_THRESHOLD = 0.76
EMPTY_SLOT_GRAY_CC_THRESHOLD = 0.78


def is_overeat_confirm_texts(texts: Iterable[str]) -> bool:
    """Return True if OCR lines indicate the game's full-stamina / overeat confirmation prompt."""
    joined = "".join(t.strip() for t in texts if isinstance(t, str) and t.strip())
    if not joined:
        return False
    return any(kw in joined for kw in OVEREAT_CONFIRM_KEYWORDS)


def dismiss_overeat_confirm(runtime, frame: np.ndarray | None = None) -> bool:
    """Detect and cancel the "现在似乎还不是很饿，需要吃饭吗？" choice dialog without eating.

    In 《星布谷地》 this prompt renders as a standard bottom cream dialogue bubble paired with
    two right-side charcoal choice capsules (`继续食用` and `取消`). Clicking `取消` dismisses
    it cleanly without consuming food.
    """
    image = runtime.capture() if frame is None else frame
    if image is None:
        return False

    choice_hits = runtime.ocr(roi=OVEREAT_CHOICE_ROI, frame=image)
    choice_texts = [getattr(h, "text", "") for h in choice_hits]
    has_continue_choice = any(
        any(kw in t for kw in OVEREAT_CONTINUE_KEYWORDS) for t in choice_texts
    )
    cancel_hit = next(
        (
            h
            for h in choice_hits
            if any(kw in getattr(h, "text", "") for kw in OVEREAT_CANCEL_KEYWORDS)
            and getattr(h, "box", None)
        ),
        None,
    )

    confirmed = has_continue_choice
    if not confirmed:
        bubble_hits = runtime.ocr(roi=OVEREAT_BUBBLE_ROI, frame=image)
        bubble_texts = [getattr(h, "text", "") for h in bubble_hits]
        confirmed = is_overeat_confirm_texts((*choice_texts, *bubble_texts))
        if confirmed and cancel_hit is None:
            cancel_hit = next(
                (
                    h
                    for h in bubble_hits
                    if any(kw in getattr(h, "text", "") for kw in OVEREAT_CANCEL_KEYWORDS)
                    and getattr(h, "box", None)
                ),
                None,
            )

    if not confirmed:
        return False
    if cancel_hit is not None:
        runtime.click_box(cancel_hit.box, post_delay=0.35)
        runtime.log("检测到「还不是很饿」的进食确认框，已自动取消并继续。", detail=True)
        return True
    runtime.press_key(VK_ESCAPE, post_delay=0.35)
    runtime.log("检测到「还不是很饿」的进食确认框，已按 Esc 取消并继续。", detail=True)
    return True


def perform_safe_eat(
    runtime,
    food_vision: FoodVision,
    ref_frame: np.ndarray | None,
    *,
    max_attempts: int = 2,
    settle_timeout_s: float = EAT_SETTLE_TIMEOUT_S,
    poll_interval_s: float = EAT_POLL_INTERVAL_S,
) -> tuple[bool, int, np.ndarray | None]:
    """Press `[Z]` patiently to recover from 0 hunger while preventing double-Z overeat popups.

    Waits for the eating animation (~2-3s) to update the hunger HUD instead of rapidly
    re-pressing `Z` after 1.45s, and cancels any "还不是很饿" confirmation dialog if one appears.

    Returns `(recovered_ok, eats_added, latest_frame)`.
    """
    latest = ref_frame
    # Step 0: If an overeat confirmation dialog is already blocking the screen, cancel it first.
    if latest is not None and not food_vision.is_hud_visible(latest):
        if dismiss_overeat_confirm(runtime, latest):
            latest = runtime.capture()
            st_after = food_vision.inspect(latest)
            if food_vision.is_hud_visible(latest) and not st_after.hunger_zero:
                return (True, 0, latest)

    for _attempt in range(1, max(1, int(max_attempts)) + 1):
        if runtime.stopped:
            return (False, 0, latest)
        runtime.press_key(VK_Z, post_delay=0.0)
        deadline = task_time.monotonic() + max(0.5, float(settle_timeout_s))
        saw_modal = False
        while not runtime.stopped:
            remaining = deadline - task_time.monotonic()
            sleep_s = min(max(0.15, float(poll_interval_s)), max(0.0, remaining))
            if sleep_s > 0:
                runtime.sleep(sleep_s)
            if runtime.stopped:
                return (False, 0, latest)
            latest = runtime.capture()
            hud_up = food_vision.is_hud_visible(latest)
            st = food_vision.inspect(latest)
            if hud_up and not st.hunger_zero:
                return (True, 1, latest)
            # If pressing Z opened an overeat confirmation modal (occluding the bottom-right HUD),
            # cancel it immediately — the game itself confirmed hunger is already above 0.
            if not hud_up:
                if dismiss_overeat_confirm(runtime, latest):
                    saw_modal = True
                    latest = runtime.capture()
                    st_after = food_vision.inspect(latest)
                    if not (st_after.hud_visible and st_after.hunger_zero):
                        return (True, 0, latest)
                    break
            if task_time.monotonic() >= deadline:
                break
        if saw_modal:
            continue
        # Final check before retrying Z: make sure no confirmation dialog is sitting on screen.
        if latest is not None and dismiss_overeat_confirm(runtime, latest):
            latest = runtime.capture()
            st_after = food_vision.inspect(latest)
            if not (st_after.hud_visible and st_after.hunger_zero):
                return (True, 0, latest)
        # Re-check slot before sending a second Z in case food just ran out.
        if latest is not None:
            st_retry = food_vision.inspect(latest)
            if st_retry.hud_visible and not st_retry.food_configured:
                return (False, 0, latest)
    return (False, 0, latest)


@dataclass(frozen=True)
class FoodStatus:
    hud_visible: bool
    hunger_zero: bool
    food_configured: bool
    zero_score: float = 0.0
    empty_score: float = 0.0

    @property
    def should_eat(self) -> bool:
        return self.hud_visible and self.hunger_zero and self.food_configured


class FoodVision:
    """Fast (<0.2ms) background-invariant detector for zero-hunger auto-eating (`Z`)."""

    def __init__(self, image_root: Path = RESOURCE / "image" / "exploration"):
        self._image_root = image_root
        self._z_tpl = self._load_bgr("food_z_key.png")
        self._empty_gray = self._load_gray("food_empty.png")
        self._zero_mask = self._load_gray("food_zero_mask.png")

    def _load_bgr(self, filename: str) -> np.ndarray | None:
        path = self._image_root / filename
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        return np.ascontiguousarray(raw) if raw is not None and raw.ndim == 3 else None

    def _load_gray(self, filename: str) -> np.ndarray | None:
        path = self._image_root / filename
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        return np.ascontiguousarray(raw) if raw is not None and raw.ndim == 2 else None

    @property
    def ready(self) -> bool:
        return self._z_tpl is not None and self._empty_gray is not None and self._zero_mask is not None

    def _match_hunger_zero(self, frame: np.ndarray) -> float:
        """Return correlation score (>= ZERO_MASK_CC_THRESHOLD) if hunger displays orange `0`, else 0.0."""
        if self._zero_mask is None:
            return 0.0
        rx, ry, rw, rh = HUNGER_ZERO_ROI
        roi = frame[ry : ry + rh, rx : rx + rw]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        orange = (
            (hsv[:, :, 0] >= 4)
            & (hsv[:, :, 0] <= 22)
            & (hsv[:, :, 1] >= 135)
            & (hsv[:, :, 2] >= 135)
        )
        px_count = int(np.count_nonzero(orange))
        # Single orange "0" at 1280x720 has ~85 pixels; fast-reject everything else in <0.03ms.
        if px_count < 45 or px_count > 135:
            return 0.0
        ys, xs = np.nonzero(orange)
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        # Reject multi-digit numbers (e.g. "10" / "20" have width >= 18px) or random blobs.
        if not (7 <= bw <= 16 and 11 <= bh <= 21):
            return 0.0
        # Confirm hollow center of "0".
        cx0 = x0 + max(1, bw // 3)
        cx1 = x1 - max(1, bw // 3) + 1
        cy0 = y0 + max(2, bh // 3)
        cy1 = y1 - max(2, bh // 3) + 1
        if cx1 > cx0 and cy1 > cy0 and float(np.mean(orange[cy0:cy1, cx0:cx1])) > 0.35:
            return 0.0
        mask_u8 = orange.astype(np.uint8) * 255
        if mask_u8.shape[0] < self._zero_mask.shape[0] or mask_u8.shape[1] < self._zero_mask.shape[1]:
            return 0.0
        res = cv2.matchTemplate(mask_u8, self._zero_mask, cv2.TM_CCOEFF_NORMED)
        res = np.where(np.isfinite(res) & (res <= 1.01), res, 0.0)
        return float(cv2.minMaxLoc(res)[1])

    def is_hud_visible(self, frame: np.ndarray | None) -> bool:
        """Return True if the bottom-right `[Z]` quick-eat keycap HUD is visible."""
        if frame is None or frame.ndim != 3 or frame.shape[0] < 720 or frame.shape[1] < 1280:
            return False
        return self._has_z_keycap(frame)

    def _has_z_keycap(self, frame: np.ndarray) -> bool:
        if self._z_tpl is None:
            return False
        rx, ry, rw, rh = FOOD_Z_ROI
        crop = frame[ry : ry + rh, rx : rx + rw]
        th, tw = self._z_tpl.shape[:2]
        if crop.shape[0] < th or crop.shape[1] < tw:
            return False
        cc_map = cv2.matchTemplate(crop, self._z_tpl, cv2.TM_CCOEFF_NORMED)
        _, cc_val, _, cc_loc = cv2.minMaxLoc(cc_map)
        if float(cc_val) < Z_KEY_CC_THRESHOLD:
            return False
        lx, ly = int(cc_loc[0]), int(cc_loc[1])
        patch = crop[ly : ly + th, lx : lx + tw]
        sq_score = 1.0 - float(cv2.matchTemplate(patch, self._z_tpl, cv2.TM_SQDIFF_NORMED)[0, 0])
        return sq_score >= Z_KEY_SQ_THRESHOLD

    def _empty_slot_score(self, frame: np.ndarray) -> float:
        """Grayscale NCC against the crossed spoon-and-fork placeholder (invariant to translucent bg tint)."""
        if self._empty_gray is None:
            return 0.0
        rx, ry, rw, rh = FOOD_SLOT_ROI
        crop_gray = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2GRAY)
        th, tw = self._empty_gray.shape[:2]
        if crop_gray.shape[0] < th or crop_gray.shape[1] < tw:
            return 0.0
        res = cv2.matchTemplate(crop_gray, self._empty_gray, cv2.TM_CCOEFF_NORMED)
        res = np.where(np.isfinite(res) & (res <= 1.01), res, 0.0)
        return float(cv2.minMaxLoc(res)[1])

    def inspect(self, frame: np.ndarray | None) -> FoodStatus:
        """Inspect whether hunger is 0 and a quick-eat food item is equipped on `[Z]`."""
        if frame is None or frame.ndim != 3 or frame.shape[0] < 720 or frame.shape[1] < 1280 or not self.ready:
            return FoodStatus(False, False, False)

        # Stage 1: ultra-fast orange "0" check (<0.03ms rejection on 99.9% of frames).
        zero_score = self._match_hunger_zero(frame)
        if zero_score < ZERO_MASK_CC_THRESHOLD:
            return FoodStatus(False, False, False, zero_score=zero_score)

        # Stage 2: confirm opaque `[Z]` keycap is visible right next to the orange "0".
        if not self._has_z_keycap(frame):
            return FoodStatus(False, True, False, zero_score=zero_score)

        # Stage 3: distinguish configured food icon vs unconfigured crossed spoon-and-fork placeholder.
        empty_score = self._empty_slot_score(frame)
        configured = empty_score < EMPTY_SLOT_GRAY_CC_THRESHOLD
        return FoodStatus(
            hud_visible=True,
            hunger_zero=True,
            food_configured=configured,
            zero_score=zero_score,
            empty_score=empty_score,
        )
