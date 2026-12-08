"""Метрики Prometheus: кількість запитів і час відповіді для кожного маршруту.
Ендпоінт /metrics збирає Prometheus, дані відображає Grafana."""
import time
from fastapi import FastAPI, Request, Response
from prometheus_client import Counter, Histogram, CONTENT_TYPE_LATEST, generate_latest

REQUESTS = Counter("http_requests_total", "HTTP requests", ["service", "method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Request latency", ["service", "path"])


def setup_metrics(app: FastAPI, service: str) -> None:
    @app.middleware("http")
    async def _metrics(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        path = getattr(route, "path", request.url.path)
        if path != "/metrics":
            REQUESTS.labels(service, request.method, path, response.status_code).inc()
            LATENCY.labels(service, path).observe(time.perf_counter() - start)
        return response

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/health", tags=["service"])
    def health():
        return {"status": "ok", "service": service}
