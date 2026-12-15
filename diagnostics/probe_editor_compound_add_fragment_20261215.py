"""Contrato del splitter compuesto ante un fragmento-objeto (v5.1577).

Caso real 2026-12-15 11:51: «añade detras del hombre mirando la escena, de
rodillas un hombre calvo» se partía en dos subediciones y la segunda afeitaba
al hombre existente. Con la fusión de fragmentos, la instrucción queda como
una sola edición de adición. Los casos independientes con predicado propio,
las elípticas completas y los límites de frase conservan su separación.
Solo CPU, sin modelos generativos.
"""

from roop.img_editor.img_editor_manager import ImgEditorManager

split = ImgEditorManager._split_compound_instruction

CASES = (
    # (texto, nº de cláusulas esperado; 0 = sin partir)
    ("añade detras del hombre mirando la escena, de rodillas un hombre calvo", 0),
    ("adds behind the man watching the scene, on his knees a bald man", 0),
    ("la mujer debe ir sin zapatos, el hombre debe ir sin medias", 2),
    ("the woman must go without shoes, the man must go without stockings", 2),
    ("pon a la mujer una falda roja, al hombre una camisa azul", 2),
    ("adds a chair, a table and a lamp", 2),  # comportamiento previo, sin cambio
    ("añade una silla, una mesa y una lámpara", 0),
    ("la mujer debe ir sin ropa, añade un perro", 2),
    ("add a bald man on his knees behind the man", 0),
    ("añade detrás del hombre un hombre calvo de rodillas; la mujer debe ir sin zapatos", 2),
)


def main() -> int:
    failures = []
    for text, expected in CASES:
        got = split(text)
        ok = len(got) == expected
        print(f"{'PASS' if ok else 'FAIL'} [{expected}] {text!r} -> {got}")
        if not ok:
            failures.append(text)

    aligned = ImgEditorManager._align_compound_regions(
        "adds behind the man watching the scene, on his knees a bald man",
        ["man", "knees"], "man")
    ok = aligned == []
    print(f"{'PASS' if ok else 'FAIL'} align del caso real -> {aligned}")
    if not ok:
        failures.append("align")

    print(f"\n{len(CASES) + 1 - len(failures)}/{len(CASES) + 1} PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
