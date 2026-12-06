FROM node:24-bookworm-slim AS web
WORKDIR /src/services/web
COPY services/web/package*.json ./
COPY services/web/vendor ./vendor
RUN npm ci --no-audit --no-fund
COPY services/web ./
COPY services/agent/src/aims_agent/fixtures ../agent/src/aims_agent/fixtures
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM python:3.14-slim
WORKDIR /opt/aims
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/aims/ingestion
COPY services/agent ./agent
# The member server may write answers through the model gateway, so the client ships by default.
ARG AIMS_AGENT_EXTRAS=http,llm
RUN python -m pip install --no-cache-dir "./agent[${AIMS_AGENT_EXTRAS}]"
COPY services/ingestion/src ./ingestion
COPY --from=web /src/services/web/out ./web
USER 10001:10001
CMD ["python", "-m", "aims_agent.server", "--qdrant", "--host", "0.0.0.0", "--web", "/opt/aims/web"]
