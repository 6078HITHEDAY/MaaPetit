"""Read-only star-sea (星海) screen-state recognition.

The recognizer consumes one game frame plus an injected OCR callable. It never
touches the controller, never sends input, and never guesses: when the visible
evidence is not strong enough it reports :class:`StarseaScene.UNKNOWN` instead
of inventing a region or a travel state.

Reference geometry is the project's normalized 1280x720 frame. Other frame
sizes (for example a 1152x720 16:10 portal capture) are scaled by aspect ratio
before the ROIs are sampled.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Protocol

import numpy as np

from maapetit.agent.img_types import Frame

if TYPE_CHECKING:
    from maapetit.agent.protocols import RuntimeProtocol

REFERENCE_SIZE = (1280, 720)
Roi = tuple[int, int, int, int]

# Calibrated against the supplied 1600x1000 video frames (16:9 game image
# letterboxed by 50 px vertically), expressed in the 1280x720 reference space.
ROI_REGION: Roi = (55, 48, 250, 58)
ROI_COLLECT: Roi = (960, 105, 245, 72)
ROI_PROMPT: Roi = (850, 410, 300, 80)
ROI_MAP_HEADER: Roi = (25, 52, 180, 48)
ROI_ISLAND_NAME: Roi = (955, 155, 250, 65)
ROI_MAP_ACTION: Roi = (965, 495, 235, 65)

_REGION_RE = re.compile(r"([A-Za-z])\s*(\d{2})\s*区")
_ISLAND_HEADING_RE = re.compile(r"([一-鿿]{1,8}屿)")

TRAVEL_PROMPT_WORDS = ("传送到这里",)
MAP_HEADER_WORDS = ("星海地图",)
LANDING_PROMPT_WORDS = ("停船登陆",)

STARSEA_ROIS: dict[str, Roi] = {
    "region": ROI_REGION,
    "collect": ROI_COLLECT,
    "prompt": ROI_PROMPT,
    "map_header": ROI_MAP_HEADER,
    "island_name": ROI_ISLAND_NAME,
    "map_action": ROI_MAP_ACTION,
}

_WEIGHT_REGION = 0.45
_WEIGHT_COLLECT = 0.35
_WEIGHT_PROMPT = 0.25
_WEIGHT_MAP_HEADER = 0.55
_IN_STARSEA_THRESHOLD = 0.50

_PROGRESS_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})")


class OcrHitLike(Protocol):
    """Structural subset of ``maapetit.agent.daily.runtime.OCRHit``."""

    @property
    def text(self) -> str: ...

    @property
    def box(self) -> tuple[int, int, int, int]: ...

    @property
    def score(self) -> float: ...


OcrFn = Callable[[Frame, Roi], Sequence[OcrHitLike]]


class StarseaScene(StrEnum):
    """Visible star-sea screen state derived from the current frame."""

    UNKNOWN = "unknown"
    STARSEA_SAILING = "starsea_sailing"
    STARSEA_LANDING = "starsea_landing"
    STARSEA_MAP = "starsea_map"


@dataclass(frozen=True)
class StarseaObservation:
    """Immutable result of one read-only frame inspection."""

    scene: StarseaScene
    region_code: str | None = None
    region_name: str | None = None
    collect_progress: tuple[int, int] | None = None
    travel_prompt: bool = False
    landing_prompt: bool = False
    island_name: str | None = None
    prompt_text: str | None = None
    confidence: float = 0.0
    evidence: tuple[str, ...] = ()
    ocr_available: bool = False

    @property
    def in_starsea(self) -> bool:
        return self.scene is not StarseaScene.UNKNOWN


def scale_roi(roi: Roi, width: int, height: int) -> Roi:
    """Scale a 1280x720 reference ROI into a concrete frame, clamped in bounds."""
    ref_w, ref_h = REFERENCE_SIZE
    x, y, w, h = roi
    x0 = max(0, min(width - 1, int(round(x * width / ref_w))))
    y0 = max(0, min(height - 1, int(round(y * height / ref_h))))
    x1 = max(x0 + 1, min(width, int(round((x + w) * width / ref_w))))
    y1 = max(y0 + 1, min(height, int(round((y + h) * height / ref_h))))
    return (x0, y0, x1 - x0, y1 - y0)


def _unknown(*evidence: str, ocr_available: bool = False) -> StarseaObservation:
    return StarseaObservation(
        scene=StarseaScene.UNKNOWN,
        evidence=tuple(evidence),
        ocr_available=ocr_available,
    )


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _read_compact(
    ocr: OcrFn,
    frame: Frame,
    roi: Roi,
    evidence: list[str],
    *,
    label: str,
) -> tuple[str, bool]:
    """Run OCR over one scaled ROI; never let OCR failures escape."""
    try:
        hits = tuple(ocr(frame, roi))
    except Exception as error:  # OCR backends raise heterogeneous exceptions.
        evidence.append(f"{label}:ocr_error:{type(error).__name__}")
        return "", False
    text = _compact("".join(hit.text for hit in hits))
    if text:
        evidence.append(f"{label}:{text}")
    return text, True


def _parse_region(text: str) -> tuple[str | None, str | None]:
    match = _REGION_RE.search(text)
    if match is None:
        return (None, None)
    code = f"{match.group(1).upper()}{match.group(2)}"
    prefix = "".join(ch for ch in text[: match.start()] if "一" <= ch <= "鿿")[-4:]
    return (code, prefix or None)


def _parse_progress(text: str) -> tuple[int, int] | None:
    """Parse ``current/total`` and tolerate one leading icon glyph.

    The collect counter uses a star icon whose OCR often joins the number
    (for example ``812/14`` for 12/14). When the parsed current exceeds the
    total, keep only as many rightmost digits as the total has; a genuine
    invalid pair such as ``14/12`` stays rejected because both values already
    have the same width.
    """
    for match in _PROGRESS_RE.finditer(text):
        current, total = int(match.group(1)), int(match.group(2))
        if not 0 <= total <= 999:
            continue
        width = len(str(total))
        digits = str(current)
        if len(digits) > width:
            digits = digits[-width:]
        repaired = int(digits)
        if 0 <= repaired <= total:
            return (repaired, total)
    return None


def observe_starsea(frame: Frame, ocr: OcrFn) -> StarseaObservation:
    """Inspect one frame and return a conservative star-sea observation.

    HUD and map cues are read from separate calibrated ROIs. The map title,
    selected island name, teleport action, and boat landing prompt are distinct
    observations; none of the latter two is inferred from a region code.
    """
    if frame.ndim != 3 or frame.shape[2] < 3 or frame.shape[0] < 180 or frame.shape[1] < 320:
        return _unknown("invalid_frame")

    height, width = frame.shape[:2]
    evidence: list[str] = []
    ocr_available = False

    region_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_REGION, width, height), evidence, label="region"
    )
    ocr_available |= ok
    collect_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_COLLECT, width, height), evidence, label="collect"
    )
    ocr_available |= ok
    prompt_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_PROMPT, width, height), evidence, label="prompt"
    )
    ocr_available |= ok
    header_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_MAP_HEADER, width, height), evidence, label="map_header"
    )
    ocr_available |= ok
    island_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_ISLAND_NAME, width, height), evidence, label="island_name"
    )
    ocr_available |= ok
    action_text, ok = _read_compact(
        ocr, frame, scale_roi(ROI_MAP_ACTION, width, height), evidence, label="map_action"
    )
    ocr_available |= ok

    if not ocr_available:
        return _unknown(*evidence, ocr_available=False)

    region_code, region_name = _parse_region(region_text)
    collect_progress = _parse_progress(collect_text)
    travel_word = next((word for word in TRAVEL_PROMPT_WORDS if word in action_text), None)
    landing_word = next((word for word in LANDING_PROMPT_WORDS if word in prompt_text), None)
    travel_prompt = travel_word is not None
    island_match = _ISLAND_HEADING_RE.search(island_text)
    island_name = island_match.group(1) if island_match else None
    map_open = MAP_HEADER_WORDS[0] in header_text
    # Region + collection HUD identifies sailing; a landing prompt is an
    # independent cue. The exact map title identifies map mode; the button and
    # readable island heading enrich its evidence but cannot create map mode.
    hud_recognized = region_code is not None and collect_progress is not None
    if landing_word:
        scene = StarseaScene.STARSEA_LANDING
    elif map_open:
        scene = StarseaScene.STARSEA_MAP
    elif hud_recognized:
        scene = StarseaScene.STARSEA_SAILING
    else:
        scene = StarseaScene.UNKNOWN
    if scene is StarseaScene.STARSEA_MAP and not (island_name and travel_prompt):
        evidence.append("map_target_details_incomplete")

    weight = (
        (_WEIGHT_REGION if region_code is not None else 0.0)
        + (_WEIGHT_COLLECT if collect_progress is not None else 0.0)
        + (_WEIGHT_PROMPT if landing_word else 0.0)
        + (_WEIGHT_MAP_HEADER if map_open else 0.0)
    )
    return StarseaObservation(
        scene=scene,
        region_code=region_code,
        region_name=region_name,
        collect_progress=collect_progress,
        travel_prompt=travel_prompt,
        landing_prompt=landing_word is not None,
        island_name=island_name,
        prompt_text=travel_word or landing_word,
        confidence=min(1.0, weight),
        evidence=tuple(evidence),
        ocr_available=True,
    )


def observe_runtime(runtime: RuntimeProtocol, frame: Frame | None = None) -> StarseaObservation:
    """Read one frame through an existing runtime without touching input.

    Only ``capture`` and ``ocr`` are used; no click, key press, or task call is
    reachable from this helper.
    """
    source = runtime.capture() if frame is None else frame

    def ocr(image: Frame, roi: Roi) -> Sequence[OcrHitLike]:
        return runtime.ocr(roi=roi, frame=image)

    return observe_starsea(source, ocr)


class StarseaVision:
    """Object wrapper mirroring the recognizer used by the target state machine."""

    def observe(self, frame: Frame, ocr: OcrFn) -> StarseaObservation:
        return observe_starsea(frame, ocr)


def empty_frame(height: int = 720, width: int = 1280) -> Frame:
    """Neutral frame helper for tests and callers that need a placeholder."""
    return np.zeros((height, width, 3), dtype=np.uint8)


__all__ = [
    "MAP_HEADER_WORDS",
    "OcrFn",
    "OcrHitLike",
    "REFERENCE_SIZE",
    "ROI_COLLECT",
    "ROI_MAP_HEADER",
    "ROI_ISLAND_NAME",
    "ROI_MAP_ACTION",
    "ROI_PROMPT",
    "ROI_REGION",
    "STARSEA_ROIS",
    "StarseaObservation",
    "StarseaScene",
    "StarseaVision",
    "TRAVEL_PROMPT_WORDS",
    "empty_frame",
    "observe_runtime",
    "observe_starsea",
    "scale_roi",
]
