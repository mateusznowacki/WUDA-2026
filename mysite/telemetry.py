"""OpenTelemetry initialization, logging filter, and lazy instrument accessors."""

import logging
import os
from contextlib import contextmanager
from functools import lru_cache

try:
    from opentelemetry import metrics, trace
except ImportError:  # pragma: no cover - fallback when OTel is not installed locally
    metrics = None
    trace = None

logger = logging.getLogger(__name__)

_initialized = False
_tracer_provider = None
_meter_provider = None


class OtelContextFilter(logging.Filter):
    """Ensure otelTraceID and otelSpanID exist on every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        trace_id = getattr(record, "otelTraceID", "0")
        span_id = getattr(record, "otelSpanID", "0")
        if trace_id == "0" and trace is not None:
            span = trace.get_current_span()
            ctx = span.get_span_context() if span is not None else None
            if ctx is not None and ctx.is_valid:
                trace_id = format(ctx.trace_id, "032x")
                span_id = format(ctx.span_id, "016x")
        record.otelTraceID = trace_id
        record.otelSpanID = span_id
        return True


class _NoOpSpan:
    def set_attribute(self, key, value):
        pass


class _NoOpTracer:
    @contextmanager
    def start_as_current_span(self, name, *args, **kwargs):
        yield _NoOpSpan()


class _NoOpCounter:
    def add(self, amount, attributes=None):
        pass


class _NoOpHistogram:
    def record(self, amount, attributes=None):
        pass


@lru_cache(maxsize=1)
def get_tracer():
    """Return the polls tracer lazily so it binds after post_fork initialization."""
    if trace is None:
        return _NoOpTracer()
    return trace.get_tracer("polls")


@lru_cache(maxsize=1)
def get_polls_instruments():
    """Return (votes_counter, vote_errors_counter, vote_duration_histogram) lazily."""
    if metrics is None:
        return _NoOpCounter(), _NoOpCounter(), _NoOpHistogram()
    meter = metrics.get_meter("polls")
    votes_counter = meter.create_counter(
        name="polls.votes",
        unit="{vote}",
        description="Total number of votes cast",
    )
    vote_errors_counter = meter.create_counter(
        name="polls.vote.errors",
        unit="{error}",
        description="Total number of failed vote attempts",
    )
    vote_duration_histogram = meter.create_histogram(
        name="polls.vote.duration",
        unit="s",
        description="Duration of vote view handling",
    )
    return votes_counter, vote_errors_counter, vote_duration_histogram


def _observe_questions(options):
    from django.db import close_old_connections
    from opentelemetry.metrics import Observation

    close_old_connections()
    try:
        from polls.models import Question

        count = Question.objects.count()
    except Exception:
        logger.debug("Skipping polls.questions observation; database unavailable", exc_info=True)
        return
    finally:
        close_old_connections()
    yield Observation(count)


def init_telemetry():
    """Initialize OpenTelemetry tracing, metrics, and auto-instrumentation once per process."""
    global _initialized, _tracer_provider, _meter_provider
    if _initialized:
        return
    if os.environ.get("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return
    if trace is None or metrics is None:
        logger.warning("OpenTelemetry packages not installed; skipping telemetry initialization")
        return

    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.instrumentation.logging import LoggingInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    service_name = os.environ.get("OTEL_SERVICE_NAME", "polls")
    service_version = os.environ.get("OTEL_SERVICE_VERSION", "1.0.0")
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")
    insecure_env = os.environ.get("OTEL_EXPORTER_OTLP_INSECURE")
    if insecure_env is not None:
        insecure = insecure_env.strip().lower() in ("1", "true", "yes", "on")
    else:
        insecure = endpoint.startswith("http://")

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": service_version,
        }
    )

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=insecure))
    )
    trace.set_tracer_provider(tracer_provider)
    _tracer_provider = tracer_provider

    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, insecure=insecure)
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(meter_provider)
    _meter_provider = meter_provider

    os.environ.setdefault("OTEL_PYTHON_LOG_CORRELATION", "true")
    DjangoInstrumentor().instrument()
    PsycopgInstrumentor().instrument()
    LoggingInstrumentor().instrument(set_logging_format=False)

    get_tracer.cache_clear()
    get_polls_instruments.cache_clear()

    meter = metrics.get_meter("polls")
    meter.create_observable_gauge(
        name="polls.questions",
        callbacks=[_observe_questions],
        unit="{question}",
        description="Number of questions in the database",
    )

    _initialized = True


def shutdown_telemetry():
    """Flush and shut down OpenTelemetry providers cleanly on worker exit."""
    global _initialized, _tracer_provider, _meter_provider
    if not _initialized:
        return
    for provider in (_tracer_provider, _meter_provider):
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                logger.debug("Error shutting down telemetry provider", exc_info=True)
    _tracer_provider = None
    _meter_provider = None
    _initialized = False
