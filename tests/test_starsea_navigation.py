from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import pytest

from maapetit.agent.navigation.starsea_nav import (
    StarseaAction,
    StarseaNavigator,
    StarseaPhase,
    StarseaTarget,
)
from maapetit.agent.navigation.starsea_vision import (
    STARSEA_ROIS,
    StarseaObservation,
    StarseaScene,
    empty_frame,
    observe_runtime,
    observe_starsea,
    scale_roi,
)

# Synthetic, non-private region labels. The recognizer must extract the code
# with its regex rather than depending on any literal island/player token.
REGION_H84 = "示例H84区"
REGION_H83 = "示例H83区"


@dataclass
class Hit:
    text: str
    box: tuple[int, int, int, int] = (0, 0, 1, 1)
    score: float = 1.0


class FakeOcr:
    """ROI-aware OCR double that also works after ROI scaling."""

    def __init__(
        self,
        *,
        region: str = "",
        collect: str = "",
        prompt: str = "",
        header: str = "",
        island: str = "",
        action: str = "",
        error: bool = False,
    ) -> None:
        self.values = {
            "region": region,
            "collect": collect,
            "prompt": prompt,
            "map_header": header,
            "island_name": island,
            "map_action": action,
        }
        self.error = error
        self.calls: list[tuple[int, int, int, int]] = []

    def __call__(self, frame, roi):
        self.calls.append(roi)
        x, y, w, h = roi
        assert 0 <= x < frame.shape[1] and 0 <= y < frame.shape[0]
        assert x + w <= frame.shape[1] and y + h <= frame.shape[0]
        if self.error:
            raise RuntimeError("ocr backend down")
        height, width = frame.shape[:2]
        cx, cy = x + w / 2, y + h / 2
        best_name = ""
        best_dist = float("inf")
        for name, reference in STARSEA_ROIS.items():
            ex, ey, ew, eh = scale_roi(reference, width, height)
            dist = ((cx - (ex + ew / 2)) ** 2 + (cy - (ey + eh / 2)) ** 2) ** 0.5
            if dist < best_dist:
                best_name, best_dist = name, dist
        assert best_dist <= 1.0, f"unexpected ROI {roi} nearest {best_name} d={best_dist}"
        value = self.values[best_name]
        return [Hit(value)] if value else []


def _observe(**kwargs):
    return observe_starsea(empty_frame(), FakeOcr(**kwargs))


class TestStarseaVision:
    @pytest.mark.parametrize("island", ["雪泉屿", "海滩屿"])
    def test_video_map_header_button_and_selected_island(self, island: str) -> None:
        obs = _observe(header="星海地图", island=island, action="传送到这里")
        assert obs.scene is StarseaScene.STARSEA_MAP
        assert obs.island_name == island
        assert obs.travel_prompt is True
        assert obs.prompt_text == "传送到这里"

    @pytest.mark.parametrize(("region", "code"), [(REGION_H84, "H84"), (REGION_H83, "H83")])
    def test_region_hud_and_collect_progress_identify_sailing(
        self, region: str, code: str
    ) -> None:
        obs = _observe(region=region, collect="旅行漂流星收集4/14")
        assert obs.scene is StarseaScene.STARSEA_SAILING
        assert obs.region_code == code
        assert obs.collect_progress == (4, 14)

    def test_region_code_alone_is_not_a_scene_or_arrival_evidence(self) -> None:
        obs = _observe(region=REGION_H84)
        assert obs.scene is StarseaScene.UNKNOWN
        assert obs.region_code == "H84"

    def test_landing_prompt_is_distinct_state(self) -> None:
        obs = _observe(prompt="F 停船登陆")
        assert obs.scene is StarseaScene.STARSEA_LANDING
        assert obs.landing_prompt is True
        assert obs.travel_prompt is False

    def test_no_old_guessed_map_or_travel_words(self) -> None:
        assert _observe(header="星海星 区域负荷").scene is StarseaScene.UNKNOWN
        assert _observe(prompt="出行准备 准备前往其他区域").scene is StarseaScene.UNKNOWN

    def test_map_header_alone_identifies_map_without_inventing_island(self) -> None:
        obs = _observe(header="星海地图")
        assert obs.scene is StarseaScene.STARSEA_MAP
        assert obs.island_name is None
        assert obs.travel_prompt is False

    def test_ocr_error_and_invalid_frame_are_safe(self) -> None:
        failed = _observe(error=True)
        assert failed.scene is StarseaScene.UNKNOWN
        assert failed.ocr_available is False
        invalid_ocr = FakeOcr()
        invalid = observe_starsea(np.zeros((720, 1280), dtype=np.uint8), invalid_ocr)
        assert invalid.scene is StarseaScene.UNKNOWN
        assert invalid_ocr.calls == []

    def test_scaled_rois_and_runtime_adapter(self) -> None:
        ocr = FakeOcr(region=REGION_H84, collect="4/14")
        obs = observe_starsea(empty_frame(width=1152), ocr)
        assert obs.scene is StarseaScene.STARSEA_SAILING
        assert len(ocr.calls) == 6
        frame = empty_frame()
        runtime = SimpleNamespace(
            capture=lambda: frame, ocr=lambda *, roi, frame=None: ocr(frame, roi)
        )
        assert observe_runtime(runtime).scene is StarseaScene.STARSEA_SAILING
        assert len(ocr.calls) == 12


def _observation(
    scene,
    *,
    region_code=None,
    collect_progress=(1, 14),
    landing_prompt=False,
    island_name=None,
):
    return StarseaObservation(
        scene=scene,
        region_code=region_code,
        collect_progress=collect_progress,
        landing_prompt=landing_prompt,
        island_name=island_name,
        confidence=1.0,
    )


class TestStarseaNavigator:
    def test_target_normalization(self):
        target = StarseaTarget(" h 8 4 ", island_name=" 雪泉屿 ")
        assert target.region_code == "H84"
        assert target.display_name == "雪泉屿 H84"
        with pytest.raises(ValueError):
            StarseaTarget("雪泉屿")

    def test_target_region_is_center_phase_not_island_arrival(self):
        nav = StarseaNavigator(StarseaTarget("H84", "雪泉屿"), confirm_frames=1)
        result = nav.step(_observation(StarseaScene.STARSEA_SAILING, region_code="H84"))
        assert result.action is StarseaAction.SAIL_TO_ISLAND
        assert result.phase is StarseaPhase.REGION_CENTER
        assert "继续航行" in result.reason

    def test_other_region_hud_never_reports_arrival(self):
        nav = StarseaNavigator(StarseaTarget("H84"), confirm_frames=1)
        result = nav.step(_observation(StarseaScene.STARSEA_SAILING, region_code="H83"))
        assert result.action is StarseaAction.OBSERVE
        assert result.action is not StarseaAction.ARRIVED
        assert result.phase is StarseaPhase.SAILING_TO_ISLAND

    def test_landing_prompt_is_separate_and_not_claimed_as_landed(self):
        nav = StarseaNavigator(StarseaTarget("H84", "雪泉屿"), confirm_frames=1)
        result = nav.step(
            _observation(
                StarseaScene.STARSEA_LANDING, region_code="H84", landing_prompt=True
            )
        )
        assert result.action is StarseaAction.LANDING_READY
        assert result.phase is StarseaPhase.LANDING_READY
        assert "不宣称已经登陆" in result.reason

    def test_stall_timeout_uses_elapsed_seconds_not_step_count(self):
        now = [100.0]
        nav = StarseaNavigator(
            StarseaTarget("H84"),
            confirm_frames=1,
            stall_timeout_seconds=5.0,
            clock=lambda: now[0],
        )
        sailing = _observation(StarseaScene.STARSEA_SAILING, region_code="H83")
        for _ in range(100):
            assert nav.step(sailing).action is StarseaAction.OBSERVE
        assert nav.step(sailing).stalled_seconds == 0
        now[0] += 4.9
        assert nav.step(sailing).action is StarseaAction.OBSERVE
        now[0] += 0.1
        blocked = nav.step(sailing)
        assert blocked.action is StarseaAction.BLOCKED
        assert blocked.stalled_seconds == pytest.approx(5.0)

    def test_unknown_resets_elapsed_stall(self):
        now = [0.0]
        nav = StarseaNavigator(
            StarseaTarget("H84"),
            confirm_frames=1,
            stall_timeout_seconds=2.0,
            clock=lambda: now[0],
        )
        sailing = _observation(StarseaScene.STARSEA_SAILING, region_code="H83")
        nav.step(sailing)
        now[0] += 1.5
        nav.step(_observation(StarseaScene.UNKNOWN))
        nav.step(sailing)
        now[0] += 1.5
        assert nav.step(sailing).action is StarseaAction.OBSERVE

    def test_map_recommends_two_stage_trip(self):
        nav = StarseaNavigator(StarseaTarget("H84", "雪泉屿"), confirm_frames=1)
        decision = nav.step(_observation(StarseaScene.STARSEA_MAP))
        assert decision.action is StarseaAction.SELECT_TARGET
        assert "月亮中央" in decision.reason and "航行到岛屿" in decision.reason

    def test_unknown_is_safe_observation(self):
        nav = StarseaNavigator(StarseaTarget("H84", "雪泉屿"), confirm_frames=1)
        decision = nav.step(_observation(StarseaScene.UNKNOWN))
        assert decision.action is StarseaAction.OBSERVE
        assert decision.phase is StarseaPhase.UNKNOWN
        assert "证据不足" in decision.reason

    def test_scene_confirmation_debounces_single_frame(self):
        nav = StarseaNavigator(StarseaTarget("H84", "雪泉屿"), confirm_frames=2)
        first = nav.step(_observation(StarseaScene.STARSEA_MAP))
        second = nav.step(_observation(StarseaScene.STARSEA_MAP))
        assert first.action is StarseaAction.OBSERVE
        assert first.phase is StarseaPhase.UNKNOWN
        assert second.action is StarseaAction.SELECT_TARGET
        assert second.phase is StarseaPhase.MAP_OPEN
