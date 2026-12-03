FROM node:22-bookworm-slim AS dashboard
WORKDIR /build
COPY dashboard/package*.json ./
RUN npm ci --ignore-scripts
COPY dashboard/ .
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
RUN useradd --system --uid 10001 warehouse && mkdir .demo-data && chown warehouse .demo-data
COPY warehouse_demo/ warehouse_demo/
COPY warehouse_modeling_agent/ warehouse_modeling_agent/
COPY examples/ examples/
COPY eval/ eval/
COPY --from=dashboard /build/dist/ dashboard/dist/
USER warehouse
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=3s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health',timeout=2).close()"]
CMD ["python", "-S", "-m", "warehouse_demo", "--serve", "--host", "0.0.0.0"]
