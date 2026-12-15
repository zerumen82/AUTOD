# Automatic colour preservation — draft, not implemented

Approved intent: keep UI unchanged, distinguish pure colour from material/shape
automatically, preserve source geometry/texture only for pure colour, retain
native RGB routes for all other requests. User permits the Qwen3.5 trial and
isolated CPU portable runtime; asks for no added censorship filters.

Candidate must first clear semantic validation, including known material and
ambiguous requests, and demonstrate useful recall/time/RAM. Qwen2.5 7B binary
and extraction are rejected; Qwen3.5 binary80 is still running. No production
module/config dispatch has been added. Do not treat this draft as approval of
unmeasured behaviour or evidence that a category is solved.

If the measured candidate is sufficient:

- Run a local CPU semantic decision on the full ORIGINAL user instruction,
  without relying on a translation that might omit a qualifier. Use the frozen
  binary question, strict boolean schema, stop/no-refusal requirement. Any
  uncertainty/error preserves the existing generated RGB route.
- Consider the decision only for existing measured local surface/recolour
  candidates; skip global body frame, pose, uncovered/covered body, adds/removes,
  scene replacement, multiple measured targets and other incompatible routes.
  Derive eligibility from existing semantic facts and measured regions, never
  garment/material/edit word lists.
- Prime the decision before diffusion generation; close the owned CPU server
  before GPU work. A bounded configurable cache stores only text decisions for
  retries. Never start a heavy model inside each _prompt_authority_facts call
  or blindly after a render when RAM may be occupied by Comfy weights.
- Preserve geometry using source SAM contour and statistically measured target
  palette, never raw generated pixel coordinates. Protect face ROIs/exterior
  exactly. Keep the saved-raw palette prototype as the starting measurement,
  with configurable work size/tile bounds, coherence/coverage/change checks and
  native RGB fallback when a single palette would not fulfil the request.
- Keep per-job decisions explicit or keyed by full request/config identity;
  no shared mutable "active request" flag across concurrent UI jobs.
- Reuse existing body/recolour finishing entry points without narrowing any
  material, pattern, local part or multi-person routes. Do not put heavy LLM
  calls into general CPU semantic probes.
- Verify full real renders of colour edits plus a material/shape control,
  relevant contracts/regressions, independent review and fresh build/UI.
  Saved-raw recomposition alone is not an end-to-end render.

NLI update (2026-12-13, measured): the pinned int8 ONNX artifact
(onnx-community mDeBERTa XNLI, 354.661.218 bytes, SHA verified) does not
discriminate meaning under ONNXRuntime CPU (verified identical on system
1.25.1 and project venv 1.23.2) — classic
entailment/contradiction controls score ~0.50/~0.01 for every pair, the empty
pair included, and the frozen benchmark accepts 0 cases at every grid point
on development prior64 (validation types80/holdout24/adult12 also 0 accepted,
0 false-color). Rejected as a decider in int8 form; see
nli_benchmark_freeze.json, nli_gate_analysis.json and
nli_sanity_controls/report.json. The fp16 artifact from the same repo was
also rejected on 2026-12-13: ONNXRuntime Python (1.25.1 system CPU and
1.23.2 venv CPU/CUDA) refuses to load it with a graph type error
(float16 vs float at the embeddings Cast); see nli_fp16_load_*. The
uncensored Qwen3.5 variant scored
77/80 with 3 false-color on types80 and 12/12 no-refusal on structured adult
edits, so it is likewise not a sole decider. The ORIGINAL MoritzLaurer
weights (safetensors, transformers in the project venv) do discriminate
classic NLI (9/10 controls), but with the frozen generic hypotheses the
colour gates are near-zero coverage and the amended exclusion gate already
has one false-color on untouched validation types80 — rejected without
retuning (nli_original_gate_analysis.json). Note: types80/holdout24 have
now been seen by the original model; any redesigned hypotheses require
fresh unseen validation. A subsequent bounded v2 iteration (short
hypotheses, fresh validation80/holdout24 written and frozen before
inference) was also rejected on development: the short colour hypothesis
collapsed (true-case median entailment 0.071) while short non-colour
hypotheses stopped being entailed by colour changes; exhaustive dev-grid
search found at most 1/16 true accepts at zero false-colour, below the
pre-registered >=6/16 proceed floor, so the fresh sets were never run and
remain unseen. See nli_hypotheses_v2_freeze.json and
nli_v2_dev_selection.json. The automatic-classifier route is closed unless
the user opens a new separately scoped proposal. No production routing changed.

Version rule: bump required files to v5.1558 before closing this turn with code.
No package updates, commits, model downloads beyond the explicit two trials,
or new UI controls. No visual category closed without the user's PASS.
