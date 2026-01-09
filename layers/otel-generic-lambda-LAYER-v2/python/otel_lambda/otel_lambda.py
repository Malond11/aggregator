"""
OTEL Generic Lambda Layer v2

Changes from v1:
- BatchLogRecordProcessor instead of SimpleLogRecordProcessor (reduces per-log latency)
- Complete flush() that flushes logs+traces+metrics (ensures delivery before Lambda freeze)
- set_logging_format=False (avoids conflict with Powertools JSON logging)
- Fail-fast if OTEL_EXPORTER_OTLP_ENDPOINT is missing (explicit error vs silent failure)
- Telemetry stats: log count, span count, flush timing
"""

import logging
import os
import time
from opentelemetry import trace, metrics, _logs
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, LogExporter, LogExportResult
from opentelemetry.sdk.resources import Resource, SERVICE_NAME, SERVICE_NAMESPACE
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler as BaseLoggingHandler, LogData
import json
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.instrumentation.aws_lambda import AwsLambdaInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from typing import Sequence


def _sanitize_for_otel(value):
    """
    Sanitize a value for OTEL attributes.
    OTEL only accepts: bool, str, bytes, int, float, or sequences of these.
    """
    if value is None:
        return None  # Will be filtered out
    if isinstance(value, (bool, str, bytes, int, float)):
        return value
    if isinstance(value, dict):
        # Convert dict to JSON string
        try:
            return json.dumps(value, default=str)
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, (list, tuple)):
        # Sanitize each element, filter out None
        sanitized = [_sanitize_for_otel(v) for v in value]
        return [v for v in sanitized if v is not None]
    # For any other type, convert to string
    return str(value)


class SanitizingLoggingHandler(BaseLoggingHandler):
    """
    Custom LoggingHandler that sanitizes log record attributes before processing.
    
    OTEL attributes only accept primitive types (bool, str, bytes, int, float).
    This handler converts dicts to JSON strings and filters out None values.
    """
    
    # Standard LogRecord attributes that should NOT be modified
    STANDARD_ATTRS = frozenset({
        'name', 'msg', 'args', 'created', 'filename', 'funcName', 'levelname',
        'levelno', 'lineno', 'module', 'msecs', 'pathname', 'process',
        'processName', 'relativeCreated', 'stack_info', 'exc_info', 'exc_text',
        'thread', 'threadName', 'taskName', 'message',
        # OTEL-added attributes
        'otelSpanID', 'otelTraceID', 'otelTraceSampled', 'otelServiceName',
    })
    
    def emit(self, record):
        # Inject ATA context into every record without overwriting explicit extras
        try:
            from otel_lambda.ata_context import get_ata_context  # Local import to avoid init-order issues
            ata_ctx = get_ata_context()
            if ata_ctx:
                for key, value in ata_ctx.items():
                    if key.startswith('_') or key in self.STANDARD_ATTRS:
                        continue
                    if not hasattr(record, key):
                        setattr(record, key, value)
        except Exception:
            # Do not break logging if context injection fails
            pass

        # Sanitize only non-standard (extra) attributes in the record
        if hasattr(record, '__dict__'):
            for key, value in list(record.__dict__.items()):
                # Skip private, standard, and OTEL attributes
                if key.startswith('_') or key in self.STANDARD_ATTRS:
                    continue
                
                sanitized = _sanitize_for_otel(value)
                if sanitized is None:
                    # Set to empty string instead of deleting - safer
                    setattr(record, key, "")
                elif sanitized != value:
                    setattr(record, key, sanitized)
        
        # Call parent emit
        super().emit(record)


class CountingLogExporter(LogExporter):
    """Wrapper that counts logs exported and tracks export timing."""
    
    def __init__(self, wrapped_exporter: LogExporter):
        self._wrapped = wrapped_exporter
        self.total_logs_exported = 0
        self.total_export_calls = 0
        self.total_export_time_ms = 0.0
        self.last_batch_size = 0
        self.last_export_time_ms = 0.0
    
    def export(self, batch: Sequence[LogData]) -> LogExportResult:
        start = time.perf_counter()
        result = self._wrapped.export(batch)
        elapsed_ms = (time.perf_counter() - start) * 1000
        
        batch_size = len(batch)
        self.total_logs_exported += batch_size
        self.total_export_calls += 1
        self.total_export_time_ms += elapsed_ms
        self.last_batch_size = batch_size
        self.last_export_time_ms = elapsed_ms
        
        return result
    
    def shutdown(self) -> None:
        self._wrapped.shutdown()
    
    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._wrapped.force_flush(timeout_millis)
    
    def get_stats(self) -> dict:
        return {
            "total_logs_exported": self.total_logs_exported,
            "total_export_calls": self.total_export_calls,
            "total_export_time_ms": round(self.total_export_time_ms, 2),
            "avg_export_time_ms": round(self.total_export_time_ms / max(1, self.total_export_calls), 2),
            "avg_batch_size": round(self.total_logs_exported / max(1, self.total_export_calls), 1),
        }
    
    def reset_stats(self):
        self.total_logs_exported = 0
        self.total_export_calls = 0
        self.total_export_time_ms = 0.0


class CountingSpanExporter(SpanExporter):
    """Wrapper that counts spans exported and tracks export timing."""
    
    def __init__(self, wrapped_exporter: SpanExporter):
        self._wrapped = wrapped_exporter
        self.total_spans_exported = 0
        self.total_export_calls = 0
        self.total_export_time_ms = 0.0
    
    def export(self, spans) -> SpanExportResult:
        start = time.perf_counter()
        result = self._wrapped.export(spans)
        elapsed_ms = (time.perf_counter() - start) * 1000
        
        self.total_spans_exported += len(spans)
        self.total_export_calls += 1
        self.total_export_time_ms += elapsed_ms
        
        return result
    
    def shutdown(self) -> None:
        self._wrapped.shutdown()
    
    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._wrapped.force_flush(timeout_millis)
    
    def get_stats(self) -> dict:
        return {
            "total_spans_exported": self.total_spans_exported,
            "total_export_calls": self.total_export_calls,
            "total_export_time_ms": round(self.total_export_time_ms, 2),
        }
    
    def reset_stats(self):
        self.total_spans_exported = 0
        self.total_export_calls = 0
        self.total_export_time_ms = 0.0


class OTEL_GENERIC_LAMBDA:
        
    def instrument(self):
        # set_logging_format=False to avoid conflict with Powertools JSON logging
        LoggingInstrumentor().instrument(set_logging_format=False)
        RequestsInstrumentor().instrument()
        # NOTE: AwsLambdaInstrumentor is NOT called here because it causes circular import
        # when instrumenting at module load time (lambda_handler not yet defined).
        # Lambda tracing can be done via AWS X-Ray layer if needed.

    def __init__(self):
        # Fail-fast: Require OTEL_EXPORTER_OTLP_ENDPOINT when layer is used
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        if not endpoint:
            raise RuntimeError(
                "OTEL_EXPORTER_OTLP_ENDPOINT is required but not set. "
                "Set this environment variable to the OTLP collector endpoint "
                "(e.g., http://localhost:4318 or your production collector URL)."
            )

        OTEL_SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "stacktracer")
        OTEL_SERVICE_NAMESPACE = os.getenv("OTEL_SERVICE_NAMESPACE", "stacktracer-dev")

        self.tracer_provider = None
        self.meter_provider = None
        self.logger_provider = None
        self.handler = None
        self.counters = {}
        self.gauges = {}
        self.histograms = {}
        self._log_exporter = None
        self._span_exporter = None
        
        resource = Resource(attributes={
            SERVICE_NAME: OTEL_SERVICE_NAME,
            SERVICE_NAMESPACE: OTEL_SERVICE_NAMESPACE
        })

        # Traces - with counting wrapper
        self.tracer_provider = TracerProvider(resource=resource)
        trace.set_tracer_provider(self.tracer_provider)
        self._span_exporter = CountingSpanExporter(OTLPSpanExporter())
        span_processor = BatchSpanProcessor(self._span_exporter)
        self.tracer_provider.add_span_processor(span_processor)
        
        if not self.tracer_provider:
            print("Tracer initialization failed.")

        # Metrics
        metrics_exporter = OTLPMetricExporter()
        self.reader = PeriodicExportingMetricReader(metrics_exporter)
        self.meter_provider = MeterProvider(metric_readers=[self.reader], resource=resource)
        metrics.set_meter_provider(self.meter_provider)

        self.meter = metrics.get_meter(OTEL_SERVICE_NAME)

        if not self.meter_provider:
            print("Metrics initialization failed.")

        # Logs - using BatchLogRecordProcessor with counting wrapper
        self._log_exporter = CountingLogExporter(OTLPLogExporter())
        self.logger_provider = LoggerProvider(resource=resource)
        self.logger_provider.add_log_record_processor(BatchLogRecordProcessor(self._log_exporter))
        _logs.set_logger_provider(self.logger_provider)
        self.handler = SanitizingLoggingHandler(level=logging.DEBUG, logger_provider=self.logger_provider)

        # Filter to prevent recursion: exclude OTEL internal loggers
        # Without this, OTEL's internal warnings trigger more logs → infinite recursion
        class OTELInternalFilter(logging.Filter):
            def filter(self, record):
                # Skip logs from opentelemetry internals to prevent recursion
                return not record.name.startswith('opentelemetry')
        
        self.handler.addFilter(OTELInternalFilter())

        # Attach handler to ROOT logger to capture ALL application logs (including Powertools)
        # This is the key fix - previously only attached to OTEL_SERVICE_NAME logger
        root_logger = logging.getLogger()
        root_logger.addHandler(self.handler)
        
        # Also keep a reference logger for direct OTEL logging if needed
        self.logger = logging.getLogger(OTEL_SERVICE_NAME)
        self.logger.setLevel(logging.DEBUG)

        if not self.logger:
            print("Logger initialization failed; using default logger.")

    def record_counter(self, metric_name: str, value: int):
        metric_name = "custom_" + metric_name
        if metric_name not in self.counters:
            self.counters[metric_name] = self.meter.create_counter(
                metric_name,
                description=f"Dynamic counter for {metric_name}"
            )
        self.counters[metric_name].add(value)

    def record_counter_with_attributes(self, metric_name: str, value: int, attributes: dict):
        metric_name = "custom_" + metric_name
        if metric_name not in self.counters:
            self.counters[metric_name] = self.meter.create_counter(
                metric_name,
                description=f"Dynamic counter for {metric_name}"
            )
        self.counters[metric_name].add(value, attributes)

    def record_gauge(self, metric_name: str, value: int):
        metric_name = "custom_" + metric_name
        if metric_name not in self.gauges:
            self.gauges[metric_name] = self.meter.create_gauge(
                metric_name,
                description=f"Dynamic gauge for {metric_name}"
            )
        self.gauges[metric_name].set(value)
    
    def record_gauge_with_attributes(self, metric_name: str, value: int, attributes: dict):
        metric_name = "custom_" + metric_name
        if metric_name not in self.gauges:
            self.gauges[metric_name] = self.meter.create_gauge(
                metric_name,
                description=f"Dynamic gauge for {metric_name}"
            )
        self.gauges[metric_name].set(value, attributes)

    def record_histogram(self, metric_name: str, value: int):
        metric_name = "custom_" + metric_name
        if metric_name not in self.histograms:
            self.histograms[metric_name] = self.meter.create_histogram(
                metric_name,
                description=f"Dynamic histogram for {metric_name}"
            )
        self.histograms[metric_name].record(value)
    
    def record_histogram_with_attributes(self, metric_name: str, value: int, attributes: dict):
        metric_name = "custom_" + metric_name
        if metric_name not in self.histograms:
            self.histograms[metric_name] = self.meter.create_histogram(
                metric_name,
                description=f"Dynamic histogram for {metric_name}"
            )
        self.histograms[metric_name].record(value, attributes)

    def flush(self, print_stats: bool = True) -> dict:
        """
        Flush all telemetry providers to ensure data is exported before Lambda freezes.
        
        IMPORTANT: Call this at the end of every Lambda invocation (in finally block)
        to ensure BatchSpanProcessor and BatchLogRecordProcessor export buffered data.
        
        Args:
            print_stats: If True, prints export statistics to stdout (default: True)
        
        Returns:
            dict with export statistics including timing and counts
        """
        flush_start = time.perf_counter()
        stats = {
            "flush_time_ms": 0.0,
            "traces": {"flush_time_ms": 0.0},
            "logs": {"flush_time_ms": 0.0},
            "metrics": {"flush_time_ms": 0.0},
        }
        
        # Flush traces
        if self.tracer_provider:
            try:
                t0 = time.perf_counter()
                self.tracer_provider.force_flush()
                stats["traces"]["flush_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            except Exception as e:
                print(f"[OTEL] Trace flush warning: {e}")
        
        # Flush logs
        if self.logger_provider:
            try:
                t0 = time.perf_counter()
                self.logger_provider.force_flush()
                stats["logs"]["flush_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            except Exception as e:
                print(f"[OTEL] Log flush warning: {e}")
        
        # Flush metrics
        if self.meter_provider:
            try:
                t0 = time.perf_counter()
                self.meter_provider.force_flush()
                stats["metrics"]["flush_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            except Exception as e:
                print(f"[OTEL] Metrics flush warning: {e}")
        
        if self.reader:
            try:
                self.reader.force_flush()
            except Exception as e:
                print(f"[OTEL] Metrics reader flush warning: {e}")
        
        # Collect exporter stats
        if self._log_exporter:
            stats["logs"].update(self._log_exporter.get_stats())
        if self._span_exporter:
            stats["traces"].update(self._span_exporter.get_stats())
        
        stats["flush_time_ms"] = round((time.perf_counter() - flush_start) * 1000, 2)
        
        if print_stats:
            log_stats = stats.get("logs", {})
            trace_stats = stats.get("traces", {})
            print(f"[OTEL] Export Stats: "
                  f"logs={log_stats.get('total_logs_exported', 0)} "
                  f"({log_stats.get('total_export_time_ms', 0):.1f}ms), "
                  f"spans={trace_stats.get('total_spans_exported', 0)} "
                  f"({trace_stats.get('total_export_time_ms', 0):.1f}ms), "
                  f"flush={stats['flush_time_ms']:.1f}ms")
        
        return stats
    
    def get_export_stats(self) -> dict:
        """Get current export statistics without flushing."""
        stats = {"logs": {}, "traces": {}}
        if self._log_exporter:
            stats["logs"] = self._log_exporter.get_stats()
        if self._span_exporter:
            stats["traces"] = self._span_exporter.get_stats()
        return stats
    
    def reset_export_stats(self):
        """Reset export statistics counters (useful between Lambda invocations)."""
        if self._log_exporter:
            self._log_exporter.reset_stats()
        if self._span_exporter:
            self._span_exporter.reset_stats()

    def init_metrics(self):
        self.counters = {}
        self.gauges = {}
        self.histograms = {}
