"""Audit conservative scope coverage and local semantic goal verification."""

import os
import sys
import json
import re
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
import torch  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402
from roop.img_editor.nlp.semantic_analyzer import _resolve_semantic_model  # noqa: E402

torch.set_num_threads(4)
folder = root / "logs/perfect_20261213/qwen_surface_policy"
policy = dict(
    min_color_similarity=0.2,
    min_color_margin=0.0,
    token_other_minimum=0.25,
    token_other_margin=0.05,
)
(folder / "guard_policy_v2.json").write_text(
    json.dumps(policy, indent=2), encoding="utf-8"
)
concepts = json.loads((folder / "property_concepts.json").read_text(encoding="utf-8"))
manager = ImgEditorManager()


def tokens(value):
    return re.findall(r"[^\W_]+(?:[-'’][^\W_]+)*", value.casefold())


def scope_of(text, goals):
    if len(manager._instruction_clauses(text)) != 1:
        return None
    if len(manager._split_compound_instruction(text)) > 1:
        return None
    if len(goals) == 1:
        match = re.search(
            r"(?<!\w)" + re.escape(goals[0]) + r"(?!\w)[.!?\s]*$", text, re.IGNORECASE
        )
        if match and re.search(
            r"\b(?:to|a|de|en)\s+$", text[: match.start()], re.IGNORECASE
        ):
            return goals[0]
    phrases = manager._determiner_phrases(text)
    count = sum(
        len(re.findall(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, re.IGNORECASE))
        for value in phrases
    )
    tail = manager._imperative_change(text)
    if tail:
        return tail if count == 1 else None
    scope = manager._requested_change_scope(text)
    if (
        scope.strip() != text.strip()
        and phrases
        and text.strip().casefold().startswith(phrases[0].casefold())
    ):
        queries = manager._visual_request_queries([text])
        return queries[0] if len(queries) == 1 else None
    return None


v3 = json.loads((folder / "v3/report.json").read_text(encoding="utf-8"))["rows"]
v3 += json.loads((folder / "v3_holdout/report.json").read_text(encoding="utf-8"))[
    "rows"
]
lookup = {row["prompt"]: row for row in v3 if not row["repeat"]}
v4 = json.loads((folder / "v4/report.json").read_text(encoding="utf-8"))["rows"]
rows = []
for row in v4:
    if row["repeat"]:
        continue
    first = lookup[row["prompt"]]
    rows.append(
        dict(
            prompt=row["prompt"],
            only_color=row["only_color"],
            consensus=bool(first["predicted"] and row["predicted"]),
            extraction=row["result"],
            origin="prior96",
        )
    )
for row in json.loads(
    (folder / "consensus_holdout/report.json").read_text(encoding="utf-8")
)["rows"]:
    rows.append(
        dict(
            prompt=row["prompt"],
            only_color=row["only_color"],
            consensus=row["consensus"],
            extraction=row["extraction"],
            origin="fresh64",
        )
    )
goals = sorted(
    {goal for row in rows for goal in row["extraction"].get("color_goals", [])}
)
texts = sorted(
    set(
        goals
        + [word for goal in goals for word in tokens(goal)]
        + [row["prompt"] for row in rows]
    )
)
reference, _ = _resolve_semantic_model()
started = time.monotonic()
model = SentenceTransformer(reference, device="cpu", local_files_only=True)
anchors = [
    (name, text) for name, descriptions in concepts.items() for text in descriptions
]
anchor_vectors = model.encode([text for _, text in anchors], normalize_embeddings=True)
embeddings = model.encode(texts, normalize_embeddings=True)
scores = {}
for text, embedding in zip(texts, embeddings):
    values = embedding @ anchor_vectors.T
    scores[text] = {
        name: float(
            max(
                values[i] for i, (category, _) in enumerate(anchors) if category == name
            )
        )
        for name in concepts
    }
semantic_seconds = time.monotonic() - started
for row in rows:
    goals = row["extraction"].get("color_goals", [])
    scope = scope_of(row["prompt"], goals)
    row["scope"] = scope
    coverage = bool(scope and len(goals) == 1 and tokens(scope) == tokens(goals[0]))
    row["scope_covered"] = coverage
    proof = False
    if len(goals) == 1:
        goal = goals[0]
        score = scores[goal]
        alternative = max(value for name, value in score.items() if name != "color")
        proof = (
            score["color"] >= policy["min_color_similarity"]
            and score["color"] - alternative > policy["min_color_margin"]
        )
        for word in tokens(goal):
            value = scores[word]
            other = max(item for name, item in value.items() if name != "color")
            if (
                other >= policy["token_other_minimum"]
                and other - value["color"] > policy["token_other_margin"]
            ):
                proof = False
        row["semantic_goal_scores"] = score
    request_scores = scores[row["prompt"]]
    request_alternative = max(
        value for name, value in request_scores.items() if name != "color"
    )
    request_is_color = (
        request_scores["color"] >= policy["min_color_similarity"]
        and request_scores["color"] - request_alternative > policy["min_color_margin"]
    )
    row["semantic_request_scores"] = request_scores
    row["semantic_request_is_color"] = bool(request_is_color)
    row["semantic_goal_is_color"] = bool(proof)
    row["eligible"] = bool(row["consensus"] and coverage and proof and request_is_color)
report = dict(
    policy=policy,
    concepts=concepts,
    semantic_seconds=semantic_seconds,
    goal_scores=scores,
    rows=rows,
)
report["summary"] = dict(
    cases=len(rows),
    eligible=sum(row["eligible"] for row in rows),
    unsafe_eligible=sum(row["eligible"] and not row["only_color"] for row in rows),
    prior_unsafe=sum(
        row["eligible"] and not row["only_color"] and row["origin"] == "prior96"
        for row in rows
    ),
    fresh_unsafe=sum(
        row["eligible"] and not row["only_color"] and row["origin"] == "fresh64"
        for row in rows
    ),
)
(folder / "guard_audit_v2.json").write_text(
    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
)
print("SUMMARY", json.dumps(report["summary"]), flush=True)
print("ELIGIBLE", [row["prompt"] for row in rows if row["eligible"]], flush=True)
