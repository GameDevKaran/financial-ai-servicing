"""Optional OTLP export. No prompts, secrets, account IDs or response bodies in spans."""
from contextlib import contextmanager
from functools import wraps
import os
import inspect
import threading

_lock = threading.Lock()
_provider = None

def configure():
    global _provider
    if not os.getenv('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT'): return
    with _lock:
        if _provider is not None: return
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        _provider = TracerProvider(resource=Resource.create({'service.name':'bitfia-servicing'}))
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=3)))
        trace.set_tracer_provider(_provider)

@contextmanager
def span(name):
    if _provider is None:
        yield None
        return
    from opentelemetry import trace
    # Do not export automatic exception messages or stack traces (provider URLs may contain secrets).
    with trace.get_tracer('servicing').start_as_current_span(name,record_exception=False,set_status_on_exception=False) as current:
        try: yield current
        except Exception:
            current.set_status(trace.Status(trace.StatusCode.ERROR))
            raise

def traced(name):
    def decorate(fn):
        if inspect.iscoroutinefunction(fn):
            @wraps(fn)
            async def async_wrapped(*args, **kwargs):
                with span(name): return await fn(*args, **kwargs)
            return async_wrapped
        @wraps(fn)
        def wrapped(*args, **kwargs):
            with span(name): return fn(*args, **kwargs)
        return wrapped
    return decorate


def tag(key, value):
    if _provider is not None:
        from opentelemetry import trace
        trace.get_current_span().set_attribute(key,value)


def record_turn_metrics(metrics):
    """Export only an explicit set of numeric/boolean turn measurements."""
    for key in ('routing_ms', 'backend_ms', 'total_ms', 'retrieval_ms', 'model_ms',
                'verifier_ms', 'prompt_tokens', 'completion_tokens', 'cached_tokens',
                'retrieval_cache_hit', 'answer_cache_hit', 'provider_invoked'):
        value = metrics.get(key)
        if type(value) in (int, float, bool):
            tag('servicing.' + key, value)
