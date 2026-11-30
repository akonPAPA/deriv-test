# Contributing

This repository treats code, tests, requirements and documentation as one deliverable. A change that
leaves them out of sync is incomplete.

## Quick validation

```bash
python main.py
python validate.py
python -m unittest discover -s tests -v
python scripts/check_docs.py
```

No third-party packages are required for the core or tests.

## Workflow

1. **Open an issue / describe the change** — state the affected requirement (`MUST-*`, `SHOULD-*`,
   `KEY-1`, etc.) and the expected behaviour.
2. **Branch** from the active development branch using a descriptive name:
   `feature/...`, `fix/...`, `docs/...`.
3. **Implement** the smallest complete change. Respect the layering boundaries in
   [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
4. **Add tests** at the lowest useful layer, plus an end-to-end case if behaviour is user-visible.
5. **Update documentation** — see the trigger table in
   [docs/README.md](docs/README.md#documentation-workflow). Behaviour changes require:
   - [docs/REQUIREMENTS_TRACEABILITY.md](docs/REQUIREMENTS_TRACEABILITY.md) row/status,
   - [docs/TEST_REPORT.md](docs/TEST_REPORT.md) evidence,
   - an ADR if a decision changed,
   - `CHANGELOG.md` entry for external changes.
6. **Regenerate artifacts** when output changes:
   `python main.py` then `python validate.py`.
7. **Run the full check suite** and commit the results with the code.
8. **Open a pull request** with the problem, the decision, the evidence and the known gaps.

## Definition of done

- [ ] Behaviour is tested (unit/integration/docs, as applicable).
- [ ] `python -m unittest discover -s tests` passes.
- [ ] `python validate.py` passes; committed artifacts are reproducible.
- [ ] `python scripts/check_docs.py` passes; internal links/anchors are valid.
- [ ] Requirements traceability and test report are updated.
- [ ] ADR added/updated for significant, hard-to-reverse decisions.
- [ ] No secrets, real customer data, bearer tokens or `.env` files in the diff.
- [ ] Security implications reviewed (auth, validation, logging, PII).
- [ ] `CHANGELOG.md` updated for externally visible changes.

## Code guidelines

- Keep the default path **offline and deterministic**; no timestamps/random IDs in artifacts.
- Never log or commit bearer tokens, passwords, client secrets or customer data.
- Treat ticket text as untrusted input.
- Safety policy must be enforced in `validation.py`, not only in a prompt/string.
- Keep classifier, retrieval and generation separate; use the protocols.
- Prefer explicit errors over silent fallbacks; every fallback must be observable in the debug report.
- Do not add runtime dependencies without an ADR and a clear offline/clean-checkout story.

## Documentation guidelines

- Every non-obvious claim should point to code, a test, an artifact or a standard.
- Explain **why**, not just **what**.
- Include developer concerns (interfaces, tests, determinism) and system concerns (security,
  availability, operations, cost).
- Record rejected alternatives and their consequences.
- Update metadata (`Version`, `Last verified`) when you verify a doc.
- Do not silently delete history: supersede an ADR instead of editing its decision.

## Security disclosure

Do not open a public issue containing a vulnerability, token, credential or customer data. Use the
repository owner's private security channel. For this challenge, record the finding and a safe
reproduction in the PR description without secrets.

## Commit messages

Use a short imperative subject and a body that explains the *why* and the evidence:

```text
fix(validation): reject foreign article citations

The generator could append a source not returned by retrieval, making
grounding non-auditable. Reject it and add an adversarial test.

Requirement: MUST-5
Tests: python -m unittest tests.test_validation
```

## Branch/versioning notes

- `main` is protected in spirit: changes go through a branch and review.
- The earlier `ticket_service/` checkpoint on `main` is legacy; do not add new runtime imports to it.
  Consolidation requires a dedicated ADR and migration plan.
- Keep documentation and code changes in the same PR so the review can verify consistency.
