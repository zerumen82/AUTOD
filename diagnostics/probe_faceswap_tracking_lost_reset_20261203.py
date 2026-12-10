"""Regression for premature FaceSwap tracking resets in real long-video logs.

Uses production threshold helpers and production cache state. It does not run
model inference or render video.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.faceswap_config import get_faceswap_config  # noqa: E402


def main():
    manager = ProcessMgr.__new__(ProcessMgr)
    video = "latest_video.mp4"
    checks = []

    def check(name, condition, detail=""):
        checks.append(bool(condition))
        print(("PASS " if condition else "FAIL ") + name + (
            " | " + detail if detail else ""
        ))

    normal = {"is_close_up": False}
    closeup = {"is_close_up": True}
    setattr(manager, "_closeup_active_latest_video.mp4", False)
    setattr(manager, "_scene_state_latest_video.mp4", normal)
    check(
        "normal reset threshold is not premature",
        manager._tracking_lost_reset_threshold(video, normal) >= 14,
        "normal=14",
    )

    setattr(manager, "_closeup_active_latest_video.mp4", True)
    setattr(manager, "_scene_state_latest_video.mp4", closeup)
    check(
        "closeup reset threshold protects short occlusions",
        manager._tracking_lost_reset_threshold(video, closeup) >= 18,
        "closeup=18",
    )
    check(
        "closeup ghost limit stays conservative",
        manager._tracking_ghost_limit(video, closeup) >= 12,
        "ghost closeup=12",
    )

    setattr(manager, "_closeup_active_latest_video.mp4", False)
    setattr(manager, "_frame_count_latest_video.mp4", 100)
    hold_limit = int(get_faceswap_config()["tracking_lost_hold_normal_frames"])
    setattr(manager, "_tracking_lost_count_latest_video.mp4", hold_limit - 1)
    setattr(manager, "_hold_suppressed_until_latest_video.mp4", 90)
    setattr(manager, "_scene_state_latest_video.mp4", normal)
    if not hasattr(manager, "_has_swap_history"):
        raise RuntimeError("Production helper missing")
    setattr(manager, "_last_swap_bbox", {video: (10, 10, 90, 90)})
    check(
        "normal hold limit remains bounded",
        manager._should_hold_previous_swap(video) is True,
        f"lost={hold_limit - 1} < {hold_limit}",
    )

    setattr(manager, "_tracking_lost_count_latest_video.mp4", hold_limit)
    check(
        "normal hold ends at configured limit",
        manager._should_hold_previous_swap(video) is False,
        f"lost={hold_limit} >= {hold_limit}",
    )

    failed = sum(not result for result in checks)
    print(f"RESULT: {len(checks) - failed}/{len(checks)} PASS")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
