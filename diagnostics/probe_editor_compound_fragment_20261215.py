"""Splitter compuesto: ¿qué parte se separa y qué fragmento se pega?

Caso real 2026-12-15 11:51: «añade detras del hombre mirando la escena, de
rodillas un hombre calvo» se partió en dos subediciones; la segunda («on his
knees a bald man», sin verbo) afeitó al hombre existente en vez de añadir al
nuevo. Este probe imprime la separación actual y los ejes medidos por
cláusula para decidir la regla de fusión sin listas de palabras. Solo CPU.
"""

from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer

CASES = (
    "añade detras del hombre mirando la escena, de rodillas un hombre calvo",
    "adds behind the man watching the scene, on his knees a bald man",
    "la mujer debe ir sin zapatos, el hombre debe ir sin medias",
    "the woman must go without shoes, the man must go without stockings",
    "pon a la mujer una falda roja, al hombre una camisa azul",
    "adds a chair, a table and a lamp",
    "añade una silla, una mesa y una lámpara",
    "la mujer debe ir sin ropa, añade un perro",
    "add a bald man on his knees behind the man",
)

analyzer = LightLocalIntentAnalyzer()
for text in CASES:
    clauses = ImgEditorManager._instruction_clauses(text)
    split = ImgEditorManager._split_compound_instruction(text)
    print(f"\n{text!r}")
    print(f"  clauses={clauses}")
    print(f"  split={split if split else '[] (sin partir)'}")
    for clause in clauses:
        axes = analyzer.get_axis_scores(clause)
        top = {k: round(v, 2) for k, v in axes.items() if v > 0}
        print(
            f"    {clause!r}: bias={analyzer.get_structural_bias(clause)} "
            f"predicado={bool(ImgEditorManager._PREDICATE_RE.search(clause))} "
            f"ejes={top}"
        )
