"""Compare synthetic routing settings without a model, service, or Notion access."""
from statistics import median, quantiles
from time import perf_counter_ns

from aims_agent.retrieval import Context, RetrievalIndex

CASES = [
    ("Thanos", (), "", "ok", "retention"),
    ("AMS 장기 저장 기준", (), "", "ok", "retention"),
    ("AMS에서 장기저장으로 무엇을 선택했나요?", (), "", "ok", "retention"),
    ("Thanos를 선택한 이유", (), "", "ok", "retention"),
    ("Prometheus와 호환되나요?", (), "", "ok", "retention"),
    ("시장조사의 목적", (), "", "ok", "market"),
    ("Cytoscape는 어디에 쓰나요?", (), "", "ok", "market"),
    ("렌더러가 무엇인가요?", (), "", "ok", "market"),
    ("RAG의 후속 계획", (), "", "ok", "search"),
    ("OpenSearch가 확정됐나요?", (), "", "ok", "search"),
    ("검색을 어떤 기술로 하나요?", (), "", "ok", "search"),
    ("합성 테스트에서 검증하는 내용", (), "", "ok", "goal"),
    ("목표는 무엇인가요?", (), "", "ok", "goal"),
    ("장기 저장 기술과 렌더러", (), "", "ok", "retention"),
    ("AMS 경쟁 제품과 RAG", (), "", "ok", "market"),
    ("AMS", (), "", "needs_clarification", None),
    ("Thanos와 OpenSearch를 비교", (), "", "needs_clarification", None),
    ("AMS와 테스트의 목표", (), "", "needs_clarification", None),
    ("AMS의 데이터베이스는?", (), "", "no_results", None),
    ("우주선 추진 방식", (), "", "no_match", None),
    ("그 이유는?", (), "", "no_match", None),
    ("그 이유는?", ("project-ams",), "Thanos", "ok", "retention"),
    ("그럼 후보는?", ("project-ams", "search"), "OpenSearch", "ok", "search"),
    ("테스트 목표는?", ("project-ams", "search"), "OpenSearch", "ok", "goal"),
    ("Thanos", ("project-test", "retention"), "", "error", None),
]


def measure(index: RetrievalIndex, repeats: int = 1000) -> None:
    inputs = [(question, Context(summary, question), path) for question, path, summary, _, _ in CASES]
    for args in inputs:
        index.route_and_retrieve(*args)
    timings = []
    for _ in range(repeats):
        for args in inputs:
            started = perf_counter_ns()
            index.route_and_retrieve(*args)
            timings.append((perf_counter_ns() - started) / 1000)
    matches = 0
    for args, (*_, status, topic) in zip(inputs, CASES, strict=True):
        result = index.route_and_retrieve(*args)
        actual_topic = index.topic_for(result).id if result.documents else None
        matches += (result.status, actual_topic) == (status, topic)
    p95 = quantiles(timings, n=100)[94]
    print(f"{matches}/{len(inputs)} expected outcomes, median={median(timings):.2f}µs p95={p95:.2f}µs")


if __name__ == "__main__":
    for normalize, margin in [(False, 0), (True, 0), (True, 1), (True, 2)]:
        print(f"normalize_korean={normalize}, tie_margin={margin}: ", end="")
        measure(RetrievalIndex.synthetic(normalize_korean=normalize, tie_margin=margin))
