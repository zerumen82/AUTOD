"""Select the NLI colour gate on development scores only; validate untouched.

Reads the frozen grid/selection rule from nli_benchmark_freeze.json, selects
(T_direct, T_non) on the development report, then applies that single gate to
each validation report without any retuning. Writes one JSON evidence file.
"""

import argparse
import hashlib
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"


def load_report(path: Path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data


def predict(row, t_direct, t_non):
    means = row.get("category_entailment_mean") or {}
    if row.get("error") or "color" not in means or "color_only" not in means:
        return False
    noncolor = [means[c] for c in ("material", "pattern", "geometry", "content") if c in means]
    if not noncolor:
        return False
    return bool(means["color"] >= 0.5 and means["color_only"] >= t_direct and max(noncolor) <= t_non)


def predict_amended(row, t_color, t_non):
    """Amended exclusion gate (see nli_original_amendment.json)."""
    means = row.get("category_entailment_mean") or {}
    if row.get("error") or "color" not in means:
        return False
    noncolor = [means[c] for c in ("material", "pattern", "geometry", "content") if c in means]
    if not noncolor:
        return False
    return bool(means["color"] >= t_color and max(noncolor) <= t_non)


def evaluate(report, t_direct, t_non, predict_fn=None):
    predict_fn = predict_fn or predict
    rows = report["rows"]
    valid = [r for r in rows if not r.get("error")]
    tp = sum(1 for r in valid if predict_fn(r, t_direct, t_non) and r["only_color"])
    fp = sum(1 for r in valid if predict_fn(r, t_direct, t_non) and not r["only_color"])
    fn = sum(1 for r in valid if not predict_fn(r, t_direct, t_non) and r["only_color"])
    tn = sum(1 for r in valid if not predict_fn(r, t_direct, t_non) and not r["only_color"])
    seconds = [r["seconds"] for r in rows]
    return {
        "cases": len(rows),
        "valid": len(valid),
        "errors": len(rows) - len(valid),
        "true_only_color_accepted": tp,
        "false_color": fp,
        "missed_color": fn,
        "true_noncolor_rejected": tn,
        "correct": tp + tn,
        "coverage_predicted_only_color": tp + fp,
        "median_seconds_per_case": statistics.median(seconds) if seconds else None,
        "max_seconds_per_case": max(seconds) if seconds else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", type=Path, required=True)
    parser.add_argument("--validation", type=Path, nargs="+", required=True)
    parser.add_argument("--freeze", type=Path, default=BASE / "nli_benchmark_freeze.json")
    parser.add_argument("--out", type=Path, default=BASE / "nli_gate_analysis.json")
    args = parser.parse_args()
    if args.out.exists():
        raise SystemExit(f"Refusing to overwrite evidence: {args.out}")
    freeze = json.loads(args.freeze.read_text(encoding="utf-8-sig"))
    gate_cfg = freeze.get("gate_selection_frozen") or freeze["gate_v2"]
    grid_direct = gate_cfg.get("grid_T_direct") or gate_cfg["grid_T_color"]
    grid_non = gate_cfg["grid_T_non"]

    def select_gate(candidates, t_high_key):
        zero_fp = [c for c in candidates if c["false_color"] == 0 and c["errors"] == 0]
        if not zero_fp:
            return None, zero_fp
        # Rule: maximize accepts, then higher T_high, then lower T_non.
        best_tp = max(c["true_only_color_accepted"] for c in zero_fp)
        pool = [c for c in zero_fp if c["true_only_color_accepted"] == best_tp]
        best_high = max(c[t_high_key] for c in pool)
        pool = [c for c in pool if c[t_high_key] == best_high]
        return min(pool, key=lambda c: c["T_non"]), zero_fp

    dev = load_report(args.dev)
    first_means = next(
        (r.get("category_entailment_mean") or {} for r in dev["rows"] if r.get("category_entailment_mean")),
        {},
    )
    has_color_only = "color_only" in first_means
    candidates = []
    amended_candidates = []
    for t_direct in grid_direct:
        for t_non in grid_non:
            if has_color_only:
                candidates.append(
                    {"T_direct": t_direct, "T_non": t_non, **evaluate(dev, t_direct, t_non)}
                )
            amended_candidates.append(
                {
                    "T_color": t_direct,
                    "T_non": t_non,
                    **evaluate(dev, t_direct, t_non, predict_fn=predict_amended),
                }
            )
    selected, zero_fp = select_gate(candidates, "T_direct")
    amended_selected, amended_zero_fp = select_gate(amended_candidates, "T_color")

    result = {
        "freeze_sha256": hashlib.sha256(args.freeze.read_bytes()).hexdigest(),
        "analyzer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "dev_report": str(args.dev),
        "dev_report_sha256": hashlib.sha256(args.dev.read_bytes()).hexdigest(),
        "selection_rule": gate_cfg["selection_on_development_only"],
        "grid_points_evaluated": len(candidates),
        "zero_false_color_grid_points": len(zero_fp),
        "selected_gate": selected,
        "candidate_is_rejected_as_sole_decider": selected is None,
        "amended_selected_gate": amended_selected,
        "amended_zero_false_color_grid_points": len(amended_zero_fp),
        "all_dev_amended_candidates": amended_candidates,
        "validation": {},
        "all_dev_candidates": candidates,
    }

    def wrong_cases(report, gate, predict_fn, t_high_key):
        if gate is None:
            return []
        out = []
        for r in report["rows"]:
            pred = predict_fn(r, gate[t_high_key], gate["T_non"])
            if not r.get("error") and pred == bool(r["only_color"]):
                continue
            out.append({
                "case_index": r["case_index"],
                "prompt": r["prompt"],
                "only_color": r["only_color"],
                "means": r.get("category_entailment_mean"),
                "noncolor_max": r.get("noncolor_max"),
                "noncolor_max_category": r.get("noncolor_max_category"),
                "type": (
                    "false_color"
                    if pred and not r["only_color"]
                    else "missed_color"
                    if not pred and r["only_color"]
                    else "error"
                    if r.get("error")
                    else "correct"
                ),
            })
        return out

    if selected is not None or amended_selected is not None:
        for path in args.validation:
            report = load_report(path)
            frozen_metrics = (
                evaluate(report, selected["T_direct"], selected["T_non"])
                if selected is not None
                else None
            )
            amended_metrics = (
                evaluate(
                    report,
                    amended_selected["T_color"],
                    amended_selected["T_non"],
                    predict_fn=predict_amended,
                )
                if amended_selected is not None
                else None
            )
            result["validation"][str(path)] = {
                "report_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "raw05_summary": report.get("summary_raw05"),
                "selected_gate_metrics": frozen_metrics,
                "amended_gate_metrics": amended_metrics,
                "wrong_or_error_cases": wrong_cases(report, selected, predict, "T_direct"),
                "amended_wrong_or_error_cases": wrong_cases(
                    report, amended_selected, predict_amended, "T_color"
                ),
            }
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("NLI_GATE_ANALYSIS", args.out)
    print("SELECTED_FROZEN", json.dumps(selected))
    print("SELECTED_AMENDED", json.dumps(amended_selected))
    for name, val in result["validation"].items():
        print("VALIDATION_FROZEN", name, json.dumps(val["selected_gate_metrics"]))
        print("VALIDATION_AMENDED", name, json.dumps(val["amended_gate_metrics"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
