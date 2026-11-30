# Support Desk documentation

This documentation describes the implemented prototype and its operational limits. In the main workflow, a customer submits a ticket, support reviews the draft, and an agent publishes the reply. A separate CLI satisfies the original assignment without Keycloak, Docker, or a model key.

## Reading paths

| Reader | Read | Purpose |
|---|---|---|
| Evaluator / reviewer | [Requirements](REQUIREMENTS.md), [testing](TESTING.md) | Map the assignment to implementation and checks |
| Developer | [Architecture](ARCHITECTURE.md), [ADRs](DECISIONS.md), [contracts](CONTRACTS.md) | Understand where to change behavior and why component boundaries exist |
| System designer | [Architecture](ARCHITECTURE.md), [ADRs](DECISIONS.md), [sources](SOURCES.md) | Understand tradeoffs, failure handling, and conditions for revisiting decisions |
| Operator / support | [Runbook](OPERATIONS.md), [quick start](../README.md) | Start, recover, review, and diagnose the service |
| Contributor | [Documentation workflow](CONTRIBUTING.md) | Know which pages to update and how to refresh evidence |

## Sources of truth

1. Customer requirements are recorded in the [matrix](REQUIREMENTS.md); additional web features are listed separately.
2. Code defines behavior. ADRs explain the choices and constraints. An automated test provides evidence only for the scenario it checks.
3. External documentation explains a dependency's capabilities; it does not prove that this application uses them correctly. [SOURCES](SOURCES.md) connects each source to an inference, implementation, and check.
4. Run results are stored in [evidence](evidence/). Each report applies to its recorded source SHA-256 hashes and environment. A previous passing report does not validate changed code.

## Quick verification

From the repository root, using Python 3.12 with the requirements installed:

```bash
python tools/check_docs.py
python main.py --mode offline
python validate.py
python tools/record_validation.py --output-dir docs/evidence/native
```

The last command reruns the full validator and saves a log, JUnit XML, dependency versions, hashes, and a summary JSON. It makes no model-provider calls.
