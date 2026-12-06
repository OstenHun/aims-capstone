import type { GraphFixture } from "@/graph/types";

export const ACTIVE_GRAPH_GENERATION = "aims-demo-2026-08-18";

export const AIMS_GRAPH_FIXTURE: GraphFixture = {
  nodes: [
    {
      id: "project-ams",
      label: "Project AMS",
      kind: "project",
      summary: "Application Monitoring System 프로젝트",
      x: 0,
      y: 0,
    },
    {
      id: "decision-metrics-retention",
      label: "장기 메트릭 저장소 선택",
      kind: "decision",
      summary: "학기 이후까지 메트릭을 보존할 저장 기술을 선택",
      x: 220,
      y: 0,
    },
    {
      id: "technology-thanos",
      label: "Thanos",
      kind: "technology",
      summary: "Prometheus 호환 장기 메트릭 저장 기술",
      x: 440,
      y: 0,
    },
    {
      id: "rationale-long-term-retention",
      label: "장기 보존 필요성",
      kind: "rationale",
      summary:
        "Prometheus 단독 장기 보존의 한계와 학기 이후 추이 분석 필요",
      x: 660,
      y: 0,
    },
    {
      id: "document-ams-final-report",
      label: "AMS 최종보고서",
      kind: "document",
      summary: "Thanos 선택과 운영 근거를 기록한 프로젝트 문서",
      x: 880,
      y: 0,
    },
    {
      id: "market-research",
      label: "시장 조사",
      kind: "topic",
      summary: "경쟁 제품과 오픈소스 후보 조사",
      x: 100,
      y: 260,
    },
    {
      id: "cytoscape",
      label: "Cytoscape.js",
      kind: "technology",
      summary: "기본 그래프 렌더러 후보",
      x: 320,
      y: 300,
    },
    {
      id: "rag",
      label: "RAG 후속 단계",
      kind: "topic",
      summary: "Phase 1 이후 검토할 검색·답변 고도화",
      x: 620,
      y: 280,
    },
    {
      id: "opensearch",
      label: "OpenSearch",
      kind: "technology",
      summary: "후속 검색 인프라 후보",
      x: 840,
      y: 320,
    },
  ],
  edges: [
    {
      id: "ams-decision",
      source: "project-ams",
      target: "decision-metrics-retention",
      type: "HAS_DECISION",
      label: "결정",
    },
    {
      id: "decision-thanos",
      source: "decision-metrics-retention",
      target: "technology-thanos",
      type: "SELECTED_TECHNOLOGY",
      label: "선택 기술",
    },
    {
      id: "thanos-rationale",
      source: "technology-thanos",
      target: "rationale-long-term-retention",
      type: "EXPLAINED_BY",
      label: "선택 근거",
    },
    {
      id: "rationale-document",
      source: "rationale-long-term-retention",
      target: "document-ams-final-report",
      type: "DOCUMENTED_IN",
      label: "문서화",
    },
    {
      id: "market-cytoscape",
      source: "market-research",
      target: "cytoscape",
      type: "EVALUATES",
      label: "평가",
    },
    {
      id: "rag-opensearch",
      source: "rag",
      target: "opensearch",
      type: "MAY_USE",
      label: "후보",
    },
    {
      id: "document-market",
      source: "document-ams-final-report",
      target: "market-research",
      type: "REQUESTS",
      label: "요청",
    },
  ],
};

export const RELATION_TYPES = Array.from(
  new Set(AIMS_GRAPH_FIXTURE.edges.map((edge) => edge.type)),
).sort();
