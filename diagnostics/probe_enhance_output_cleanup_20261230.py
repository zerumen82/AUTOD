"""Exercise batch publication and cleanup with real photo files."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from ui.tabs.enhance.logic import process_batch


def main():
    source = Path(__file__).resolve().parents[1] / "testdata" / "test_face.webp"
    settings = {"accumulated_presets": ["manual"], "upscale_factor": 1,
                "recover_faces_strength": 0}
    with TemporaryDirectory() as work:
        dest = Path(work)
        original = dest / "original.png"
        with Image.open(source) as photo:
            photo.convert("RGB").resize((160, 160)).save(original)
        before = original.read_bytes()
        unrelated = dest / "unrelated.png"
        unrelated.write_bytes(before)

        def run():
            result, = process_batch([original], settings, dest, "png", False, False,
                                    clean_output_dir=True)
            assert result["success"], result
            return Path(result["output"])

        first = run()
        second = run()
        assert second.is_file() and not first.exists()
        assert original.read_bytes() == unrelated.read_bytes() == before
        with Image.open(source) as replacement:
            replacement.convert("RGB").save(second)
        edited = second.read_bytes()
        assert run().is_file() and second.read_bytes() == edited
        assert original.read_bytes() == unrelated.read_bytes() == before
    print("PASS: originals, unrelated photos and user edits survive batch cleanup")


if __name__ == "__main__":
    main()
