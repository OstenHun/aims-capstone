# Protocol contracts

> Summary: Backend Pydantic models are the single source for the generated PoC wire contract. It does not approve a production API or Agent promotion.

## Topic index

- [Authority and regeneration](#authority-and-regeneration)
- [Boundary](#boundary)

## Authority and regeneration

`aims-agent-v1.contract.json` is generated from the backend Pydantic models and
is the canonical Phase 1 request/event contract. Frontend TypeScript parsers
must reject unknown envelope and graph-command fields rather than silently
accepting protocol drift.

Edit the [Pydantic source models](../backend/src/aims_graph_agent/schemas.py), then run from the backend directory
using the environment installed by the [development guide](../../../docs/development/README.md#합성-poc-실행):

```powershell
.\.venv\Scripts\python.exe scripts\export_contract.py ..\contracts\aims-agent-v1.contract.json
.\.venv\Scripts\python.exe -m pytest tests/test_exported_contract.py
```

Do not edit the generated JSON independently. Backend Pydantic source is the single authority;
the checked-in JSON is a generated artifact used by frontend parsers and drift tests.
[test_exported_contract.py](../backend/tests/test_exported_contract.py) compares it with the live models.
Update affected consumer tests as well. The [wire behavior](../backend/README.md#wire-contract) is documented with the backend.

## Boundary

This fixture PoC contract is not approval of the production SRS or API boundary, and it does not promote a production Agent.
