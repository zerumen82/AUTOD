"""CPU regression contract for trained camera axes, without GPU or a UI.

Contrato actualizado 2026-12-15 (v5.1580): las expectativas genéricas
del probe original de 2026-10-18 («camera angle»/«view»/«shot» → default
front-right) quedaron obsoletas por el diseño v5.1531 (2026-12-10,
medido: el hash sin señal cayó en frontal con la foto ya frontal y el
viewpoint no rotó, edit_1796930475). Contrato vigente sin señal medida:
azimut del pool no frontal elegido por hash determinista del prompt
crudo, elevación emparejada (front-right→elevated, resto→eye-level) y
distancia media. Las direcciones medidas y las 96 combinaciones
entrenadas no cambian.
"""

from itertools import product
from unittest.mock import patch

from roop.img_editor.nlp.semantic_analyzer import CAMERA_POSES, camera_pose_config
from roop.img_editor.qwen_camera_comfy_client import CAMERA_AZIMUTHS, camera_pose


def _azimuth_of(pose):
    return next(
        (a for a in CAMERA_AZIMUTHS if pose.startswith(f"<sks> {a} ")), None)


def main():
    cases = [
        ("low angle shot", "low-angle shot"),
        ("high angle shot", "high-angle shot"),
        ("close-up shot", "close-up"),
        ("full body shot", "wide shot"),
        ("atrás izquierda", "back-left quarter view"),
        ("back left", "back-left quarter view"),
        ("atrás derecha", "back-right quarter view"),
        ("back right", "back-right quarter view"),
        ("front left", "front-left quarter view"),
        ("front right", "front-right quarter view"),
    ]
    failed = []
    for prompt, expected in cases:
        pose = camera_pose(prompt)
        ok = expected in pose
        print(f"{'PASS' if ok else 'FAIL'} {prompt!r}: {pose}")
        if not ok:
            failed.append((prompt, expected, pose))
    assert not failed, failed
    print(f"OK: {len(cases)} camera pose regression checks")

    # Sin dirección medida (v5.1531): pool no frontal, determinista por
    # prompt, elevación emparejada y distancia media; la variación entre
    # redacciones garantiza un lado distinto al actual.
    generic = [
        "camera angle", "view", "shot", "cambia el ángulo",
        "change the angle", "new angle", "different angle", "camera view",
        "change the view", "another view", "change shot", "different shot",
        "camera", "perspective", "angle",
    ]
    pool = [a for a in CAMERA_AZIMUTHS if a != "front view"]
    azimuths_seen = set()
    for prompt in generic:
        pose = camera_pose(prompt)
        azimuth = _azimuth_of(pose)
        assert azimuth in pool, (prompt, pose)
        assert pose.endswith("medium shot"), (prompt, pose)
        if azimuth == "front-right quarter view":
            assert "elevated shot" in pose, (prompt, pose)
        else:
            assert "eye-level shot" in pose, (prompt, pose)
        assert camera_pose(prompt) == pose, prompt
        azimuths_seen.add(azimuth)
        print(f"PASS genérico {prompt!r}: {pose}")
    assert len(azimuths_seen) >= 3, azimuths_seen
    print(f"OK: {len(generic)} generic prompts, {len(azimuths_seen)} azimuths")

    # The input is the LoRA's real trained vocabulary. Check every combination
    # to detect cross-axis contamination, rather than just the reported inputs.
    combinations = list(product(*(CAMERA_POSES[axis] for axis in (
        "azimuth", "elevation", "distance"))))
    for azimuth, elevation, distance in combinations:
        trained_pose = f"{azimuth} {elevation} {distance}"
        actual = camera_pose(trained_pose)
        assert actual == f"<sks> {trained_pose}", (trained_pose, actual)
    print(f"OK: {len(combinations)} trained camera pose combinations")

    # A configured measurement floor must actually affect selection. Restore
    # the production configuration on leaving the block. Con el suelo en
    # 1.0 ninguna medida alcanza: manda la ruta genérica (pool no frontal),
    # no la dirección medida.
    config = camera_pose_config()
    with patch.dict(config, {"signal_threshold": 1.0}):
        pose = camera_pose("low angle shot")
        assert "low-angle shot" not in pose, pose
        assert _azimuth_of(pose) in pool, pose
        assert pose.endswith("medium shot"), pose
    assert "low-angle shot" in camera_pose("low angle shot")
    print("OK: configured measurement threshold is applied")


if __name__ == "__main__":
    main()
