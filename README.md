# API change watcher

Detects what changed between two versions of a SaaS API, finds which parts of a data connector would break, and drafts a fix. An AI model only drafts; plain code verifies every draft; anything uncertain goes to a human.

**Demo:** https://api-change-watcher.onrender.com/ (the free host sleeps after 15 minutes without traffic, so the first load can take about a minute)

## The problem, in plain language

Many companies move data out of the tools they use (support desks, CRMs, billing systems) into one place for analysis. The programs that do this are called connectors. A connector is written against the exact shape of a tool's API: which fields exist, what they are called, which values they can hold, how to page through long lists. When the vendor ships a new API version, some of those details change. If nobody notices, the connector either stops working or, worse, keeps running while it loads wrong or incomplete data. Catching this by hand means reading long changelogs and re-testing everything. This demo automates the first half of that job. It compares two real versions of Intercom's public API description, works out which parts of a sample connector would break, and drafts a fix. The AI model never gets the last word: every draft is checked by code against the new API description, and anything the checks cannot settle is handed to a person.

## What it found

Worked example: Intercom API 2.16 → 2.17, checked against a small sample connector (four streams: contacts, companies, conversations, admins).

| | Count |
|---|---|
| Spec changes on the connector's 16 endpoints | 654 (237 breaking-level, 11 warnings, 406 additions) |
| Changes that actually affect this connector | 2 |
| Fixed automatically and verified | 1 |
| Sent to a human | 1 |
| Impossible to fix automatically | 0 (covered by tests; not triggered by this real pair) |

- **conversations → sla_status:** the value `cancelled` became `canceled`. There is one obvious replacement and it passes every check, so it is fixed automatically.
- **admins → avatar:** a plain image link became an object with more than one text field inside. The model picked `image_url` and the checks confirm that field exists, but no specification can prove which field the business wants, so it goes to a human.

Of 237 breaking-level changes, only two touch what this connector actually reads. Telling those two apart from the noise is the point.

## How it works

```
spec 2.16 ─┐
           ├─► diff (code) ─► what changed
spec 2.17 ─┘
sample connector manifest ─► verifier (code) ─► what breaks
                                   │
                  candidate fixes (code)
                                   ▼
        AI model picks and explains one (JSON, schema-checked)
                                   ▼
   verifier re-checks a patched copy of the manifest (code)
                                   ▼
        auto_verified │ needs_review │ cannot_fix
```

Three outcomes, and why abstaining is a feature:

- **auto_verified**: exactly one candidate, the proposal equals it, the patched manifest passes every check, nothing involved a guessed (oneOf/anyOf) schema, and confidence is not low.
- **needs_review**: anything ambiguous or uncertain: several candidates, pagination changes, approximated schemas, a value outside the candidates, a failed check, a model that abstains.
- **cannot_fix**: nothing to propose (for example a removed endpoint).

A system that must run unattended for months is only useful if it knows when to stop. A valid "I'm not sure" from the model is respected and never triggers a fallback. If the model invents a value, the verifier rejects it, and the code falls back only when exactly one safe candidate exists. Run it with "Simulate a hallucinating LLM" to watch this happen.

Providers: Groq (`openai/gpt-oss-20b`) is the primary provider. Google Gemini (`gemini-flash-lite-latest`) is the fallback; it answered a real run when it was the only provider (2026-12-02).

## What is verified, and what is NOT

- **Spec-level only.** No live Intercom calls were made. A spec change is not proof of a runtime change.
- **The sample connector is illustrative**, built from Intercom's public docs. It is not Hevo's code.
- **Approximated schemas.** 64 oneOf/anyOf unions in 2.17 (41 in 2.16) are flattened into a union of their properties; findings that depend on them are flagged `approx` and are never auto-fixed.
- **oasdiff** independently reported the avatar string → object change in manual output, but an automated comparison against it was not completed.
- **The avatar choice** among several text fields is semantically unverified, which is why it needs a human.
- **GET /contacts spec gap.** `per_page` and `starting_after` were declared as query parameters in 2.11, absent in 2.12 and 2.16, and declared again in 2.17, while `pages.next.starting_after` exists in the response in all of them. The real API's behaviour was not verified. The sample connector keeps sending both; this is reported as a warning (`param_undeclared`), and the patched manifest drops the flag because 2.17 declares them.

## Run it locally (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m api_watcher diff data\specs\2.16.yaml data\specs\2.17.yaml --scope data\scope\intercom_read_ops.txt
.\.venv\Scripts\python.exe -m api_watcher analyze --old data\specs\2.16.yaml --new data\specs\2.17.yaml --manifest data\manifests\intercom_sample.yaml --llm --show-audit
.\.venv\Scripts\python.exe -m uvicorn app:app --port 8000
.\.venv\Scripts\python.exe -m pytest -q
```

## Configuration

Copy `.env.example` to `.env`. Variable names: `GROQ_API_KEY`, `GEMINI_API_KEY`, `GROQ_MODEL`, `GEMINI_MODEL`, `LLM_PROVIDER_ORDER`. Providers in the chain are the ones whose key is present, in the order given. With no keys, only the deterministic path runs. Switching providers needs no code change.

## License

Intercom's OpenAPI spec files (MIT, Copyright Intercom, Inc.) are copied under `data/specs/` with their license text, pinned by sha256 in `data/specs.lock.json`.
