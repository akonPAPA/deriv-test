# Run evidence

The factual summary is in [TESTING](../TESTING.md). The `native` and `container` subdirectories hold results of independent runs when performed:

- `report.json`: UTC timestamp, Python/platform, installed versions, command exit codes, JUnit totals, test-case names, sample outcomes, and SHA-256 hashes of checked files.
- `run.log`: command stdout/stderr.
- `pytest.xml`: original machine-readable pytest report.

Generate native evidence from the repository root:

```bash
python tools/record_validation.py --output-dir docs/evidence/native
```

The recorder runs the documentation checker, an isolated offline CLI, and `validate.py`, which invokes pytest. Temporary CLI cache/output is removed; the validator separately checks shipped results/debug artifacts. A failing run is recorded as a failure and returns a nonzero exit code. Previous JUnit output is deleted before execution so it cannot be mistaken for a fresh report.

Environment secrets are not recorded. Package versions, command paths, and synthetic sample outcomes are saved; test data must not contain real personal requests. The recorder clears `SUPPORT_LLM_MODEL`, and the SDK test uses a mock response rather than a provider. External documentation and the live IdP are not checked by this run.

Hashes cover executable code, tests/fixtures, configuration, the lockfile, templates/static/infra, input JSON, and shipped output JSON. Documentation prose and evidence itself are excluded to avoid self-referencing hashes and allow writing the summary after a run. Compare the manifest with current files before relying on an older report. `report.json` is a verifiable local record, not a signed attestation. It makes no absolute claim about security, SLA, coverage, or production readiness.
