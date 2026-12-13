"""Read-only goal state machine for star-sea island travel.

The machine recommends screen-level steps only. It never sends input or starts tasks.
A region code confirms only the region's central moon, never an island arrival.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
import re
import time

from maapetit.agent.navigation.starsea_vision import StarseaObservation, StarseaScene

_REGION_CODE_RE = re.compile(r"[A-Za-z]\d{2}")


class StarseaAction(StrEnum):
    OBSERVE = "observe"
    OPEN_MAP = "open_map"
    SELECT_TARGET = "select_target"
    TELEPORT_TO_REGION_CENTER = "teleport_to_region_center"
    SAIL_TO_ISLAND = "sail_to_island"
    LANDING_READY = "landing_ready"
    ARRIVED = "arrived"
    BLOCKED = "blocked"


class StarseaPhase(StrEnum):
    UNKNOWN = "unknown"
    SAILING = "sailing"
    MAP_OPEN = "map_open"
    REGION_CENTER = "region_center"
    SAILING_TO_ISLAND = "sailing_to_island"
    LANDING_READY = "landing_ready"
    ARRIVED = "arrived"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class StarseaTarget:
    region_code: str
    island_name: str | None = None

    def __post_init__(self) -> None:
        code = "".join(self.region_code.split()).upper()
        if _REGION_CODE_RE.fullmatch(code) is None:
            raise ValueError(f"无效的星海区域代号: {self.region_code!r}")
        object.__setattr__(self, "region_code", code)
        name = self.island_name.strip() if self.island_name else None
        object.__setattr__(self, "island_name", name or None)

    @property
    def display_name(self) -> str:
        return f"{self.island_name} {self.region_code}" if self.island_name else self.region_code


@dataclass(frozen=True)
class StarseaDecision:
    action: StarseaAction
    phase: StarseaPhase
    reason: str
    target: StarseaTarget
    observation: StarseaObservation
    stalled_seconds: float = 0.0


@dataclass
class StarseaNavigator:
    target: StarseaTarget
    confirm_frames: int = 2
    stall_timeout_seconds: float = 30.0
    clock: Callable[[], float] = time.monotonic
    _scene: StarseaScene = field(default=StarseaScene.UNKNOWN, init=False)
    _pending_scene: StarseaScene | None = field(default=None, init=False)
    _pending_count: int = field(default=0, init=False)
    _stall_started: float | None = field(default=None, init=False)
    _blocked_scene: StarseaScene | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.confirm_frames < 1:
            raise ValueError("confirm_frames 必须 >= 1")
        if self.stall_timeout_seconds <= 0:
            raise ValueError("stall_timeout_seconds 必须 > 0")

    @property
    def phase(self) -> StarseaPhase:
        return _PHASE_BY_SCENE[self._scene]

    def reset(self) -> None:
        self._scene = StarseaScene.UNKNOWN
        self._pending_scene = None
        self._pending_count = 0
        self._stall_started = None
        self._blocked_scene = None

    def _confirm(self, scene: StarseaScene) -> StarseaScene:
        if scene is StarseaScene.UNKNOWN:
            self._pending_scene = None
            self._pending_count = 0
            self._scene = StarseaScene.UNKNOWN
            return scene
        if scene is self._scene:
            self._pending_scene = None
            self._pending_count = 0
            return scene
        if scene is self._pending_scene:
            self._pending_count += 1
        else:
            self._pending_scene = scene
            self._pending_count = 1
        if self._pending_count >= self.confirm_frames:
            self._scene = scene
            self._pending_scene = None
            self._pending_count = 0
        return self._scene

    def _elapsed(self) -> float:
        return 0.0 if self._stall_started is None else max(0.0, self.clock() - self._stall_started)

    def _decision(self, action: StarseaAction, phase: StarseaPhase, reason: str,
                  observation: StarseaObservation) -> StarseaDecision:
        return StarseaDecision(action, phase, reason, self.target, observation, self._elapsed())

    def step(self, observation: StarseaObservation) -> StarseaDecision:
        scene = self._confirm(observation.scene)
        if scene is StarseaScene.UNKNOWN or observation.scene is StarseaScene.UNKNOWN:
            self._stall_started = None
            self._blocked_scene = None
            return self._decision(StarseaAction.OBSERVE, StarseaPhase.UNKNOWN,
                                  "证据不足，保持只读观察，不推断导航状态。", observation)

        if scene is StarseaScene.STARSEA_MAP:
            self._stall_started = None
            self._blocked_scene = None
            if observation.travel_prompt:
                return self._decision(
                    StarseaAction.TELEPORT_TO_REGION_CENTER, StarseaPhase.MAP_OPEN,
                    "已见到“传送到这里”；按下后只会到区域中央月亮，之后仍需继续航行到岛屿。",
                    observation)
            return self._decision(StarseaAction.SELECT_TARGET, StarseaPhase.MAP_OPEN,
                                  f"星海地图已打开；先选择目标区域/岛屿 {self.target.display_name} 并核对名称，"
                                  f"再传送到月亮中央并航行到岛屿 {self.target.island_name or '目标岛'}。",
                                  observation)

        if scene is StarseaScene.STARSEA_LANDING or observation.landing_prompt:
            self._stall_started = None
            return self._decision(StarseaAction.LANDING_READY, StarseaPhase.LANDING_READY,
                                  "检测到“停船登陆”；这是登陆交互提示，不宣称已经登陆。", observation)

        current_code = observation.region_code
        if current_code == self.target.region_code:
            self._stall_started = None
            self._blocked_scene = None
            return self._decision(StarseaAction.SAIL_TO_ISLAND, StarseaPhase.REGION_CENTER,
                                  f"HUD 显示目标区域 {self.target.region_code}；区域码只确认中央月亮所在区域，仍需继续航行到岛屿 {self.target.island_name or '目标岛'}。",
                                  observation)

        if self._blocked_scene is not None and scene is not self._blocked_scene:
            self._blocked_scene = None
            self._stall_started = None
        if self._blocked_scene is scene:
            return self._decision(StarseaAction.BLOCKED, StarseaPhase.BLOCKED,
                                  "目标区域未变化，停滞超时，等待人工确认。", observation)
        if self._stall_started is None:
            self._stall_started = self.clock()
        elapsed = self._elapsed()
        if elapsed >= self.stall_timeout_seconds:
            self._blocked_scene = scene
            return self._decision(StarseaAction.BLOCKED, StarseaPhase.BLOCKED,
                                  f"在非目标区域 {current_code or '未知'} 停留 {elapsed:.1f} 秒，停止自动推进并等待人工确认。",
                                  observation)
        return self._decision(StarseaAction.OBSERVE, StarseaPhase.SAILING_TO_ISLAND,
                              f"当前 HUD 区域为 {current_code or '未知'}，目标区域为 {self.target.region_code}；继续只读观察。",
                              observation)


_PHASE_BY_SCENE = {
    StarseaScene.UNKNOWN: StarseaPhase.UNKNOWN,
    StarseaScene.STARSEA_SAILING: StarseaPhase.SAILING,
    StarseaScene.STARSEA_LANDING: StarseaPhase.LANDING_READY,
    StarseaScene.STARSEA_MAP: StarseaPhase.MAP_OPEN,
}

__all__ = ["StarseaAction", "StarseaDecision", "StarseaNavigator", "StarseaPhase", "StarseaTarget"]
