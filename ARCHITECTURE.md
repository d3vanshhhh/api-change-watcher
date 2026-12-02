# Architecture

## Data flow
`spec_loader` resolves local `$ref`s (memoized, cycle-guarded, no depth cap) and flattens each operation into dotted response/request paths. `differ` compares two loaded specs into typed changes. `verifier` checks the sample connector manifest against one spec and returns violations with stable ids. `candidates` proposes fixes by deterministic rules. `llm.chain` asks providers to choose among them; `verifier.check_proposal` re-verifies every answer on a patched copy; `policy.classify` decides the outcome; `pipeline.analyze` assembles the report; `web` serves it.

## Modules
| Module | Job |
|---|---|
| spec_loader.py | Load OpenAPI YAML; operation keys normalize path parameters (`{}`) so renames are not removals; counts cycles and approximated unions |
| differ.py | Typed changes (breaking/warn/info), pagination tags by path-segment equality, optional operation scope |
| manifest.py | Pydantic manifest: streams, columns, enums, pagination, undeclared params |
| verifier.py | Checks V1–V6 (operation, params, columns/types, enums, pagination, auth); `check_proposal` |
| candidates.py | Rules: descend, move, rename, enum similarity, param similarity, pagination parent/alt (max 5) |
| policy.py | `FixProposal`, `classify`, pure `apply_fix` |
| llm/ | Schema, Groq and Gemini clients (plain httpx), mock "bad" provider, chain with fallback and audit |
| pipeline.py | `analyze`: report with findings, summary, patched manifest and diff |
| web.py, static/index.html | Fixed demo pair, cached deterministic report, rate-limited LLM endpoint |

## Policies
- `auto_verified` requires: fix kind in (replace_field_path, map_enum_value, replace_param); exactly one candidate; proposal equals it; `check_proposal` passed; not approx; confidence not low.
- `needs_review` otherwise when there is anything to review; pagination changes always; approximated schemas always.
- `cannot_fix` for op_missing, required_param_unsupplied, auth_scheme_missing, or no proposal and no candidates.
- Chain: up to 2 attempts per provider (the second includes the rejection reason); a valid abstain stops the chain; the deterministic fallback runs only with exactly one non-pagination candidate. At most 8 violations are sent to a model.

## Failure modes
Provider errors (HTTP, timeout, connection, bad JSON, schema failure) fall through to the next provider and finally to the deterministic path. Keys are sent in headers only and redacted from errors. The web app accepts no paths, URLs or manifests, limits request bodies to 1 KB, and rate-limits the LLM endpoint.

## Decisions and rejected approaches
- Spike script rejected: it keyed operations by path-parameter names and capped `$ref` depth at 6 (2,193 unresolved refs), producing false removals.
- An oasdiff signature comparison reported "0 in common" because signatures never matched; discarded rather than trusted.
- The first proposal check compared sequential violation ids and would have rejected every proposal; replaced by stable keys plus a baseline of pre-existing violations.

## Root causes and lessons
- A helper script appended text to the last line of `.env`, which had no trailing newline, corrupting the Gemini key line (length 53 → 82). Lesson: never write secrets files from scripts.
- A retired Gemini model returned 404 ("no longer available to new users") and was first misdiagnosed as a key problem; the model list worked, so the key was fine.
- A rewrite dropped the `diff` command; stub tests (`pass`) hid missing coverage; a report claimed the no-LLM fallback worked while its own raw output showed otherwise; the manifest diff lines were glued together. Lesson: compare claims to raw output.
- Wrong predictions were corrected by evidence: the activity-log pagination removal was real, and `GET /contacts` did not declare `per_page`/`starting_after` in 2.16.

## External surfaces
- Intercom OpenAPI: repo `intercom/Intercom-OpenAPI` at commit `41d37651259dcf437d86f2a229a4a4ac8ed3018a`; sha256 2.16 `43c8a5939851d46db95577fe03d624223c2cde11a7d3716daf25ab746aaa0d0e`, 2.17 `c0ff7fe25c4039054186a0a50a2ad94cae1b6cbbc1956e5a6357c64e1a49ee17`.
- Groq: model `openai/gpt-oss-20b`, strict `json_schema` works and needs `additionalProperties:false` (verified 2026-12-02).
- Gemini: model `gemini-flash-lite-latest` via `/v1beta/models/{model}:generateContent`, header `x-goog-api-key`, schema without `additionalProperties`, verified end-to-end 2026-12-02.
- Hosting note: Render's free web services sleep after 15 minutes idle and take about a minute to wake.
- Measured locally on Windows (process-tree working set): 99 MB idle after ready, 104 MB peak during one /api/fix, 102 MB peak with two simultaneous /api/fix; 6.0 s to ready. Linux numbers on the host may differ.

## Progress log
- 2026-12-02 — Spike: chose Intercom; found real read-side changes between 2.16 and 2.17.
- 2026-12-02 — Deterministic loader and differ; false positives root-caused and fixed; first commit.
- 2026-12-02 — Manifest, verifier, candidates, policy.
- 2026-12-02 — LLM chain (Groq verified), deterministic fallback, adversarial "bad LLM" run.
- 2026-12-02 — Web app, tests, docs.
