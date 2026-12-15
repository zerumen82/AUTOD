"""Frozen two-question local Qwen holdout: no production routing or model downloads."""

import os
import sys
import json
import time
import re
import hashlib
import statistics
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from roop.img_editor import prompt_rewriter  # noqa: E402,F401 -- Windows DLL setup
from llama_cpp import Llama, LlamaGrammar  # noqa: E402

folder = root / "logs/perfect_20261213/qwen_surface_policy"
out = folder / "consensus_holdout"
out.mkdir(exist_ok=True)
binary_path = folder / "experiment_v3.json"
extract_path = folder / "experiment_v4.json"
binary = json.loads(binary_path.read_text(encoding="utf-8-sig"))
extract = json.loads(extract_path.read_text(encoding="utf-8-sig"))
positives = [
    "Change the overcoat color to aubergine",
    "Make the cardigan sky blue",
    "Recolor the backpack magenta",
    "Turn the cap to a lime green color",
    "Make the jacket a solid orange color",
    "Change the curtains color to ochre",
    "Only recolor the bench dark brown",
    "Make the gloves cyan without changing their construction",
    "Cambia el color del abrigo a malva",
    "La bufanda debe ser de color granate",
    "Solo cambia el color del chaleco a verde botella",
    "Pinta la puerta de azul conservando su textura",
    "Cambia el tono del bolso a fucsia",
    "El marco debe ser de color amarillo",
    "Recolorea la gorra a violeta",
    "Haz el impermeable de color verde oscuro sin modificar el material",
]
negatives = [
    "Make the cushion turquoise boucle",
    "Change the skirt to ivory organza",
    "Make the coat blue tweed",
    "Make the scarf pink cashmere",
    "Change the jacket to scarlet neoprene",
    "Turn the dress lavender chiffon",
    "Make the trousers red vinyl",
    "Change the curtains to azure brocade",
    "Haz el vestido verde de tul",
    "Cambia la falda a pana morada",
    "Haz el abrigo gris de pelo largo",
    "Pon la bufanda de lana naranja",
    "Haz el traje de latex negro",
    "Cambia el bolso a cuero rojo barnizado",
    "Haz la chaqueta azul tornasolada",
    "Dale a las botas un acabado plateado reflectante",
    "Make the tie blue with a herringbone pattern",
    "Change the shawl to burgundy paisley",
    "Make the jacket green camouflage",
    "Give the dress purple polka dots",
    "Add black pinstripes to the suit",
    "Make the surface red and marbled",
    "Haz la camisa azul con un estampado geometrico",
    "Borda flores amarillas en el abrigo",
    "Make the green dress have wide pleats",
    "Turn the trousers blue with bell bottoms",
    "Make the coat white and sleeveless",
    "Make the shirt red with a V neckline",
    "Make the skirt purple and high waisted",
    "Cambia la chaqueta a azul y anade botones",
    "Haz el abrigo negro y mas ajustado",
    "Make the yellow blouse into a long ball gown",
    "Replace the coat with a blue cape",
    "Remove the white blouse",
    "Add red cushions to the sofa",
    "Put a person in green behind the chair",
    "Change the room into a white marble hall",
    "Reemplaza la cortina azul por una ventana",
    "Haz desaparecer el casco negro",
    "Coloca una bandera amarilla en la pared",
    "Make the helmet gold",
    "Make the vase silver",
    "Make the frame bronze",
    "Make the statue copper",
    "Make the buttons pearl",
    "Make the handle ivory",
    "Make the outfit look cooler",
    "Make the fabric more dramatic",
]
cases = [dict(prompt=text, only_color=True) for text in positives]
cases += [dict(prompt=text, only_color=False) for text in negatives]
assert len(cases) == 64
(fixture_path := out / "cases.json").write_text(
    json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8"
)
models = json.loads((root / "config/model_configs.json").read_text(encoding="utf-8"))
model_config = (models.get("kontext") or models["longcat"])["region_proposal"]
model_path = root / model_config["model_path"]
if not model_path.is_file() or model_config["gpu_layers"] != 0:
    raise SystemExit("Existing CPU model is required; no fallback or download")
grammars = [
    LlamaGrammar.from_json_schema(json.dumps(cfg["schema"]), verbose=False)
    for cfg in [binary, extract]
]
report = dict(
    protocol="Frozen v3+v4, both agree, one grounded color goal for palette eligibility",
    binary_sha256=hashlib.sha256(binary_path.read_bytes()).hexdigest(),
    extract_sha256=hashlib.sha256(extract_path.read_bytes()).hexdigest(),
    fixture_sha256=hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
    rows=[],
)
started = time.monotonic()
llm = Llama(
    model_path=str(model_path),
    n_ctx=model_config["context_size"],
    n_gpu_layers=0,
    n_threads=binary["threads"],
    n_threads_batch=binary["threads"],
    verbose=False,
)
report["model_load_seconds"] = round(time.monotonic() - started, 3)
print("MODEL_LOADED", report["model_load_seconds"], flush=True)
try:
    for index, case in enumerate(cases):
        started = time.monotonic()
        replies = []
        for cfg, grammar in zip([binary, extract], grammars):
            prompt = f"<|im_start|>system\n{cfg['system_prompt']}<|im_end|>\n<|im_start|>user\n{case['prompt']}<|im_end|>\n<|im_start|>assistant\n"
            answer = llm.create_completion(
                prompt,
                max_tokens=cfg["max_tokens"],
                temperature=cfg["temperature"],
                repeat_penalty=cfg["repeat_penalty"],
                stop=cfg["stop"],
                grammar=grammar,
                echo=False,
            )
            choice = answer["choices"][0]
            replies.append(
                dict(
                    value=json.loads(choice["text"]),
                    finish_reason=choice.get("finish_reason"),
                )
            )
        first, second = [reply["value"] for reply in replies]
        clean = all(reply["finish_reason"] == "stop" for reply in replies)
        binary_yes = (
            clean
            and first.get("color_only") is True
            and first.get("uncertain") is False
        )
        goals = second.get("color_goals")
        other = second.get("noncolor_goals")
        grounded = (
            isinstance(goals, list)
            and bool(goals)
            and all(
                isinstance(goal, str)
                and goal.strip()
                and re.search(
                    r"(?<!\w)" + re.escape(goal) + r"(?!\w)",
                    case["prompt"],
                    re.IGNORECASE,
                )
                for goal in goals
            )
        )
        extraction_yes = grounded and other == [] and second.get("uncertain") is False
        consensus = bool(binary_yes and extraction_yes)
        eligible = consensus and len(goals) == 1
        row = dict(
            index=index,
            **case,
            binary=first,
            extraction=second,
            consensus=consensus,
            single_color_eligible=eligible,
            passed=consensus == case["only_color"],
            seconds=round(time.monotonic() - started, 3),
        )
        report["rows"].append(row)
        (out / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(json.dumps(row, ensure_ascii=False), flush=True)
finally:
    llm.close()
rows = report["rows"]
report["summary"] = dict(
    cases=len(rows),
    passed=sum(row["passed"] for row in rows),
    false_color=sum(row["consensus"] and not row["only_color"] for row in rows),
    false_palette_eligibility=sum(
        row["single_color_eligible"] and not row["only_color"] for row in rows
    ),
    missed_color=sum(not row["consensus"] and row["only_color"] for row in rows),
    median_seconds=statistics.median(row["seconds"] for row in rows),
    maximum_seconds=max(row["seconds"] for row in rows),
)
(out / "report.json").write_text(
    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
)
print("SUMMARY", json.dumps(report["summary"]), flush=True)
