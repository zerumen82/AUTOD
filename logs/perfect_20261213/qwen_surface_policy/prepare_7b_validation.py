"""Freeze additional semantic validation examples before running Qwen 7B."""

import hashlib
import json
from pathlib import Path

folder = Path(__file__).resolve().parent
positives = [
    "Change only the canoe's existing paint color to navy blue",
    "Recolor the ceramic bowl teal while retaining its current finish",
    "Make the cotton curtains pale yellow, keeping their weave and pleats",
    "Change the bicycle frame's color to forest green",
    "Give the wooden door a red color without changing its grain",
    "Make the existing wool scarf coral in color",
    "Keep the glass transparent but change its tint to blue",
    "Keep the same velvet jacket and change its color to purple",
    "Recolor the canvas bag pink; leave its material unchanged",
    "Change the hair color from brown to auburn, keeping the haircut",
    "Make the iris green without altering its pattern or shape",
    "Make the matte plastic case orange while preserving its finish",
    "Keep the existing metallic finish and make the helmet blue",
    "Turn the gray seat fabric into a burgundy color, keeping its texture",
    "Change the suitcase color to white, preserving its scuffs",
    "Make the painted wall darker blue, preserving all surface detail",
    "Change the existing silk blouse's color to emerald",
    "Make the rubber boots violet without altering their shine",
    "Cambia únicamente el color de la canoa a azul marino",
    "Tiñe de verde la bufanda de lana que ya lleva, conserva el tejido",
    "Mantén la chaqueta de terciopelo y cambia su color a violeta",
    "Cambia a rojo el color de la puerta sin alterar sus vetas",
    "Pon el pelo castaño rojizo conservando su corte",
    "El iris debe quedar verde con su misma forma y dibujo",
    "Cambia el tono del cristal a azul sin quitarle transparencia",
    "La maleta debe quedar blanca manteniendo sus arañazos",
    "Oscurece el azul de la pared sin cambiar su acabado",
    "Conserva el brillo metálico del casco y cambia su color a verde",
    "Haz naranja el color de la funda de plástico mate",
    "Cambia la blusa de seda actual a color turquesa",
    "Solo recolorea la tapicería de gris a rojo oscuro",
    "Mantén el mismo estampado y cambia únicamente el tono azul a verde",
]
negatives = [
    "Make the canoe navy blue fiberglass",
    "Replace the bowl with a teal porcelain one",
    "Make the curtains yellow linen instead of cotton",
    "Change the bicycle frame to green carbon fiber",
    "Make the door red lacquer with a mirror gloss",
    "Turn the scarf into coral mohair",
    "Make the glass blue and frosted",
    "Make the jacket purple chenille",
    "Give the bag a pink quilted leather finish",
    "Make the hair auburn and tightly curled",
    "Make the iris green and enlarge the pupil",
    "Change the case to polished orange metal",
    "Make the helmet blue and translucent",
    "Turn the seat upholstery into burgundy suede",
    "Make the suitcase white with a pebbled texture",
    "Make the wall blue Venetian plaster",
    "Make the blouse emerald crepe with puff sleeves",
    "Make the boots violet patent leather",
    "Cambia la canoa a fibra de vidrio azul",
    "Haz la bufanda coral de angora",
    "Quiero la chaqueta de felpa violeta",
    "Cambia la puerta a laca roja brillante",
    "Pon el pelo rojizo y recogido en una trenza",
    "Haz el iris verde con pupila de gato",
    "Haz el cristal azul esmerilado",
    "La maleta debe quedar blanca con relieve de cocodrilo",
    "Pon la pared azul con acabado de cemento rugoso",
    "Haz el casco verde con aspecto de vidrio transparente",
    "Transforma la funda en aluminio naranja cepillado",
    "Cambia la blusa a organza turquesa con transparencias",
    "Haz la tapicería roja de piel vuelta",
    "Añade un estampado verde de hojas sobre el tono azul",
    "Make the shoe blue and remove its laces",
    "Make the shirt yellow and add a pocket",
    "Make the table brown and twice as long",
    "Make the dog black and give it longer fur",
    "Move the red backpack to the left",
    "Remove the blue fence behind the person",
    "Add a yellow umbrella beside the chair",
    "Change the black hat into a helmet",
    "Make the scene feel warmer and more welcoming",
    "Make the clothing look more expensive",
    "Haz la falda roja y hasta los tobillos",
    "Pon la camisa verde con el cuello abierto",
    "Alarga las mangas del abrigo azul",
    "Añade una persona con chaleco naranja",
    "Cambia el ángulo de cámara para ver el tejado rojo desde arriba",
    "Elimina la mochila morada del banco",
]
cases = [dict(prompt=text, only_color=True) for text in positives]
cases += [dict(prompt=text, only_color=False) for text in negatives]
assert len(cases) == 80
prior = set()
for path in [folder / "experiment_v4.json", folder / "consensus_holdout/cases.json"]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    prior.update(row["prompt"] for row in (data if isinstance(data, list) else data["cases"]))
assert len({row["prompt"] for row in cases}) == len(cases)
assert not prior.intersection(row["prompt"] for row in cases)
for protocol in [3, 4]:
    experiment = json.loads((folder / f"experiment_v{protocol}.json").read_text(encoding="utf-8-sig"))
    experiment["cases"] = cases
    experiment["repeat_indices"] = []
    path = folder / f"experiment_7b_validation_v{protocol}.json"
    path.write_text(json.dumps(experiment, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path.name, len(cases), hashlib.sha256(path.read_bytes()).hexdigest())
