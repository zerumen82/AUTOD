"""CPU regression for duplicate sharpening in the TOP post-edit finish."""
from pathlib import Path
import sys
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor import top_tier_finish as top  # noqa: E402


class Finisher:
    def __init__(self, sharpen, poster):
        self.sharpen_amounts = []
        self.profile_sharpen = sharpen
        self.poster = poster

    def analyze_image(self, image, tier):
        return {
            "profile": {
                "sharpen": self.profile_sharpen,
                "poster": self.poster,
                "skip_depixelize": True,
            },
            "scores": {"poster": self.poster},
        }

    def sharpen(self, image, amount):
        self.sharpen_amounts.append(amount)
        return image

    def detail_boost(self, image, blend, use_clahe):
        return image

    def soften_poster_bands(self, image, blend):
        return image


def main() -> int:
    source = Image.new("RGB", (16, 16), (90, 100, 110))
    cases = (
        (1.0, 0.30, 0.60, 1.05),
        (1.12, 0.30, 0.60, 1.10),
        (1.0, 0.30, 0.80, 1.05),
        (1.12, 0.50, 0.60, 1.10),
    )
    for profile_amount, poster, magnitude, expected in cases:
        finisher = Finisher(profile_amount, poster)
        with (
            patch(
                "roop.img_editor.image_quality_pipeline.get_quality_finisher",
                return_value=finisher,
            ),
            patch(
                "roop.img_editor.image_quality_pipeline.quality_settings",
                return_value={
                    "realism": {
                        "preserve_skin_texture": True,
                        "sharpen_floor": 1.05,
                        "sharpen_ceiling": 1.10,
                        "max_detail_boost_blend": 0.25,
                        "enable_polish_generative": False,
                    }
                },
            ),
            patch.object(top, "_generative_polish_pass", return_value=(None, "")),
            patch.object(top, "_preserve_faces", side_effect=lambda original, edited: edited),
            patch.object(top, "_faces_keep_identity", side_effect=lambda original, before, restored, settings: (restored, "")),
        ):
            top.run_top_tier_edit_finish(
                source,
                source,
                {"body_transform": True, "magnitude": magnitude},
            )
        print(
            f"profile={profile_amount:.2f} poster={poster:.2f} "
            f"magnitude={magnitude:.2f} sharpen_calls={finisher.sharpen_amounts}"
        )
        if finisher.sharpen_amounts != [expected]:
            print(f"FAIL: expected one bounded sharpen pass at {expected:.2f}")
            return 1
    print("PASS: one bounded sharpen pass per edit finish")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
