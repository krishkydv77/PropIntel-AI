from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest  # noqa: F401

from app.core.config import settings

HTTP_REQUESTS = Counter("propintel_http_requests_total", "HTTP requests", ["method", "status"])
HTTP_LATENCY = Histogram("propintel_http_request_seconds", "HTTP latency seconds", ["method"])
LLM_CALLS = Counter("propintel_llm_calls_total", "LLM calls", ["provider", "outcome"])
IMPORT_JOBS = Counter("propintel_import_jobs_total", "Import jobs", ["status"])


def render_metrics() -> bytes:
    return generate_latest()


def setup_tracing(app):
    if not settings.otel_exporter_otlp_endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    except ImportError:  # optional dependency
        return
    provider = TracerProvider(resource=Resource.create({"service.name": settings.app_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)))
    trace.set_tracer_provider(provider)
