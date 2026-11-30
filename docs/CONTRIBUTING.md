# Documentation workflow

Documentation changes with behavior. Describing an intention does not replace implementation and verification. The [index](README.md) provides reading paths; [sources](SOURCES.md) separate external documentation statements from our architectural inferences.

## Change process

1. Find the requirement in the [matrix](REQUIREMENTS.md) and its contract. For a new requirement, add a row identifying the request source, implementation, test, and remaining limitation.
2. Describe observable behavior and write a regression scenario. The test should distinguish correct behavior from a plausible failure, such as exposing another customer's draft or publishing twice.
3. Change the code and related pages. If component, storage, or trust boundaries change, update or add an ADR: context → choice → developer/system designer rationale → alternatives → consequences → revisit condition.
4. When changing a dependency, check documentation for the installed version and the actual adapter contract. A link to latest documentation without testing the installed package is insufficient. Keep external material out of the domain KB: retrieval stays local.
5. Run the commands below. Inspect logs and warnings; explicitly record failed or unperformed checks.
6. In review, explain the user-visible change, its reason, validation, and remaining risks. Attach fresh evidence when the checked source files change.

```bash
python tools/check_docs.py
python main.py --mode offline
python validate.py
python tools/record_validation.py --output-dir docs/evidence/native
```

For dependency or container changes, also rebuild the image and run the same checks inside it. Generate evidence through the command rather than editing it manually. The [evidence rules](evidence/README.md) explain how to interpret a report and determine whether it is current.

## What to update

| Change | Documentation |
|---|---|
| Input/output fields, HTTP, statuses | CONTRACTS, README, REQUIREMENTS, tests |
| Classification, retrieval, grounding, confidence | ARCHITECTURE, DECISIONS when the approach changes, REQUIREMENTS, tests |
| Provider/prompt/cache key | SOURCES, ARCHITECTURE, OPERATIONS, pipeline/prompt versions, adapter tests |
| OIDC, roles, session, ownership | CONTRACTS, ARCHITECTURE, OPERATIONS, auth/web tests |
| Database, transactions, restart | ARCHITECTURE, ADR, OPERATIONS, recovery tests |
| Commands, Docker, versions | README, OPERATIONS, SOURCES, repeated container check |

`tools/check_docs.py` checks required pages and local Markdown links. It does not check external URLs, anchors, factual accuracy, Mermaid rendering, or requirements completeness. Review and behavioral tests detect differences between prose and code; a passing link check alone cannot do that.

Do not add complete answers keyed by ticket ID. Do not rewrite original requirements to hide an implementation limitation. Do not describe heuristic confidence as a probability. Keep provider secrets, cookies, sessions, and real customer requests out of test fixtures and evidence. Documentation-only changes do not require another costly or external model call.
