"""CPU probe for uncovered clothing zones in the Image Editor."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor.selected_region_edit import (  # noqa: E402
    _clothing_residual_threshold,
    _uncover_verification_flags,
)


def main():
    instruction_clothing, instruction_skin = _uncover_verification_flags(
        "uncover",
        "zona medida de la instrucción (segmentador)",
    )
    assert instruction_clothing
    assert instruction_skin
    assert _uncover_verification_flags("cover", "zona de ropa medida") == (False, False)
    assert _uncover_verification_flags(
        "uncover",
        "zona medida del estado (piel del sujeto)",
    ) == (False, True)
    assert _clothing_residual_threshold() <= 0.25

    print(json.dumps({
        "instruction_clothing_guard": instruction_clothing,
        "instruction_skin_guard": instruction_skin,
        "clothing_residual_threshold": _clothing_residual_threshold(),
        "passed": True,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
