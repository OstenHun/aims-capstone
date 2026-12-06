# AIMS graph-view agent backend PoC

> Summary: Run the deterministic SSE demo, opt-in AOLDA LiteLLM answers for allowlisted synthetic questions, and local dataset API. The model path never reads local datasets; keep secrets outside Git.

## Topic index

- [Run locally](#run-locally)
- [Optional AOLDA LiteLLM answer path](#optional-aolda-litellm-answer-path)
- [Local dataset boundary](#local-dataset-boundary)
- [Validation and private integration](#validation-and-private-integration)
- [Wire contract](#wire-contract)
- [Raw-output boundary](#raw-output-boundary)
- [PoC limits](#poc-limits)

This directory is a self-contained FastAPI/Pydantic v2 vertical slice for the
AIMS graph-view agent. A request produces a command-first Server-Sent Events
(SSE) response: the browser receives one validated graph action before any
answer text.

The default PoC is deterministic. It recognizes questions such as
`AMS에서 Thanos를 왜 도입했어?` and returns this graph path:

```text
project-ams
  -> decision-metrics-retention
  -> technology-thanos
  -> rationale-long-term-retention
  -> document-ams-final-report
```

The fixed rationale is that Prometheus-only retention was insufficient and AMS
needed post-semester trend analysis. It is fixture data, not live retrieval.

## Run locally

Follow the shared [setup and run guide](../../../docs/development/README.md#합성-poc-실행).
It owns the Python requirements, environment setup, and common test commands.
The examples below assume that the backend is running on `127.0.0.1:8000`.

Then issue a streaming request:

```powershell
curl.exe -N -X POST http://127.0.0.1:8000/v1/agent/runs `
  -H "Content-Type: application/json" `
  -d '{"protocol_version":"aims.agent.v1","thread_id":"thread:demo","question":"AMS에서 Thanos를 왜 도입했어?","graph_generation":"aims-demo-2026-08-18","visible_graph":{"node_ids":["project-ams","technology-thanos"]}}'
```

The `X-AIMS-Run-ID` response header is available before the first body event.
While the run remains active it can be cancelled with:

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/agent/runs/REPLACE_WITH_RUN_ID/cancel
```

## Optional AOLDA LiteLLM answer path

The default remains the deterministic fixture. To exercise the approved AOLDA
Responses API contract, copy `.env.example` to the ignored `.env.local`, set
`AIMS_LLM_ENABLED=1`, and place an AIMS-scoped virtual key in
`AOLDA_AIMS_API_KEY`. Start Uvicorn with `--env-file .env.local`. The address
and model must also be set. The example already supplies both values.

The opt-in path is deliberately narrow:

- inference base and model: `AIMS_LLM_BASE_URL` and `AIMS_LLM_MODEL` must match the
  [approved pair](src/aims_graph_agent/policy/aolda-responses.json);
- HTTPS port 443 only, without following redirects;
- request API: Responses with `store=false`, no client retry, and bounded timeout/output;
- transmitted data: one exact allowlisted question plus the checked-in synthetic Thanos context;
- graph command and citations: still produced by the validated deterministic fixture;
- unsupported questions and local real datasets: never sent to the provider.

After trimming leading/trailing whitespace, only these questions may be sent:

- `AMS에서 Thanos를 왜 도입했어?`
- `AMS에서 타노스를 왜 도입했어?`
- `Why was Thanos adopted?`

Other questions, including an allowlisted question with appended text, produce an
`unsupported_question` noop without calling the provider. A `Thanos` substring
alone does not authorize transmission in this mode. Arbitrary questions and real
document context are outside this integration's scope.

The application rejects other hosts, ports, management URLs, and model aliases.
A missing or blank key fails startup when the opt-in flag is enabled. Key validity
and scope are checked by the gateway on a request, not by local startup. Do not use
the LiteLLM master key, a provider key, a ChatGPT session/cookie, or a personal subscription.
Live verification still requires an approved virtual key and a network path that
is not blocked by the gateway's Cloudflare/WAF policy.

Only a `completed` Responses result without an error and with 1–8,000 trimmed
answer characters becomes an answer. Incomplete, failed, empty, oversized, or
timed-out results produce the sanitized terminal error. The timeout bounds the
whole Responses request as well as its HTTP operations. The application closes
its own model client at shutdown; callers own any injected planner's lifecycle.

The upstream answer is buffered before graph and answer events are emitted, then
split into SSE text chunks. Cancellation during that wait cancels and awaits the
local provider task before emitting a noop and terminal cancellation event. This
closes the local request; it does not guarantee that remote generation or billing
has stopped. The application polls for cancellation every 50 ms during the wait
and checks again before subsequent completion events.

## Local dataset boundary

`AIMS_LOCAL_DATASETS=1` enables `/v1/local/datasets/{dataset_id}/snapshot` and source/excerpt resolution for the allowlisted synthetic and real packs. Without this opt-in they return 404. Run on loopback only. Requests bind mode, dataset ID and generation; excerpt requests additionally require source version and the snapshot's `dataset_sha256`. Changed bytes or invalid provenance fail closed.

The synthetic fixture is resolved relative to this repository at
`../fixtures/graph-view-poc-v1.json`; it needs no personal hub or private dataset.
Real mode additionally requires an explicit absolute path to the supported
local JSON pack. There is no default private path and no parent-directory or
personal-hub discovery:

Use the [private local-data settings](../../../docs/development/local-data.md#설정) for the environment variables.
Missing configuration, relative paths, unreadable files, invalid content, and generation mismatches fail closed.
Setting a path does not enable HTTP dataset access; `AIMS_LOCAL_DATASETS=1` is still required.
The supported real dataset identity and generation remain explicitly allowlisted in `dataset_loader.py`.

Runtime responses project only graph/source fields, excluding evaluator answers.
The packaged validator checks integrity, unverified trust metadata, scope,
project coverage, evidence references, and evaluation diversity without executing
external scripts. The snapshot hash binds the exact file bytes; the embedded
integrity hash checks canonical content. Source URLs remain page-level Notion
links; no native block ID or immutable revision is invented. This local guard is
not production authentication or ACL. Loopback peers, request hosts, and allowed
loopback origins retain the existing HTTP restrictions.

## Validation and private integration

The default backend test suite uses the checked-in synthetic fixture and authored
real-format input generated in temporary files. All passages, UUIDs, dates, and
answers in `tests/real_format_factory.py` are invented. Its `synthetic_only=False`
and `source_match_verified=True` values only exercise fields required by the
real-pack schema; they do not assert source authenticity. These tests run the
production loader and validator, including approval, reference, hash, scope,
project-group, diversity, and malformed-input regressions. Ambient private path
configuration is cleared for this suite. LLM opt-in is disabled before test-module
collection, the ambient key is removed, and real HTTPX2 transports are blocked.
Windows asyncio's internal loopback sockets remain available. SDK request, error,
timeout, cancellation, and redirect regressions
use in-memory mock transports and synthetic credentials.

Actual private-pack integration is separate and optional. The [integration guide](../../../tests/README.md#integration)
owns its opt-in settings, command, and cleanup. It checks all projected references without printing source content.
Only that test is skipped when its flag is absent; opted-in runs fail on missing or invalid configuration.

## Wire contract

`POST /v1/agent/runs` accepts JSON and returns
`Content-Type: text/event-stream`. Every SSE `data` value is one JSON object
from the `StreamEvent` discriminated union. Each object has these envelope
fields:

```json
{
  "protocol_version": "aims.agent.v1",
  "run_id": "uuid",
  "seq": 1,
  "type": "run.started",
  "graph_generation": "aims-demo-2026-08-18",
  "timestamp": "2026-08-19T00:00:00Z",
  "payload": {}
}
```

The server-side state machine permits only:

```text
run.started
  -> graph.command | graph.noop
  -> answer.started
  -> answer.delta (zero or more)
  -> answer.completed
  -> run.completed
```

`run.error` is an explicit terminal event from any state after `run.started`.
Cancellation before the graph action emits `graph.noop` with
`fallback=show_overview`, followed by a terminal `run.error`. SSE `id` is the
same monotonically increasing integer as JSON `seq`.

The v1 graph mutation is one atomic `focus_subgraph` command. `command_id` is an
idempotency key. Targets, relation types, transition bounds, and field names are
structurally validated by Pydantic; node, edge, and relation IDs are then checked
against the requested immutable `graph_generation`.

Unknown generations, unknown visible IDs, unsupported questions, and invalid
planner commands never produce a partially trusted graph operation. They become
a typed `graph.noop` with `fallback=show_overview` and still follow the answer
event sequence.

## Raw-output boundary

The deterministic planner intentionally creates an internal model-shaped draft.
Tool arguments cross a Pydantic `GraphCommandPayload` boundary and the natural
language answer crosses a bounded string model before either is used. Internal
trace data and exception messages have no serialization path. An unexpected
failure becomes the fixed, sanitized `run.error` payload.

The route uses Starlette/FastAPI `StreamingResponse` and a small explicit SSE
encoder. The encoder is intentionally narrow and tested: `id`, `event`, one
JSON `data` line, and the required blank-line delimiter. Moving to FastAPI's
native `EventSourceResponse` later does not change the Pydantic event union or
wire contract.

The [PoC contract guide](../contracts/README.md#authority-and-regeneration) owns the Pydantic-to-JSON export command
and drift check. Generated JSON is not an independent source of truth.

The optional model wait currently emits no periodic SSE comment heartbeats. Use
this PoC on loopback; proxy idle-timeout and buffering behavior is unverified.
A POST stream is consumed with `fetch`/`ReadableStream`, so native `EventSource`
automatic retry does not apply. Resume semantics are intentionally out of scope
for this PoC.

## PoC limits

- The graph catalog is fixed in memory; the answer is fixed unless the bounded
  AOLDA LiteLLM path is explicitly enabled.
- Cancellation state is process-local and disappears when a run terminates.
- There is no cross-worker cancellation, durable replay, authentication, ACL
  enforcement, or retrieval. Model-generated prose is not semantically verified
  against the fixed citation; it is still a synthetic demonstration.
- Production code needs proxy timeout/buffering checks and a shared run store or
  message bus before using multiple workers.
