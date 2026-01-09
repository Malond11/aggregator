"""
ATA Performance Profiler

Comprehensive performance analysis and statistical tracking for the ATA pipeline.
Provides detailed timing, memory usage, database query statistics, and performance reports.
"""

import time
import threading
import statistics
import json
import os
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional, Union
from dataclasses import dataclass, field, asdict
from contextlib import contextmanager
from functools import wraps
import tracemalloc
import logging

# Optional dependency handling
try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False
    psutil = None

@dataclass
class PerformanceMetrics:
    """Container for performance metrics"""
    operation_name: str
    start_time: float
    end_time: float
    duration_ms: float
    memory_start_mb: float
    memory_end_mb: float
    memory_peak_mb: float
    cpu_percent: float
    thread_id: str
    process_id: int
    success: bool = True
    error_message: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

@dataclass 
class DatabaseMetrics:
    """Container for database operation metrics"""
    query_type: str
    collection: str
    query_duration_ms: float
    documents_scanned: int
    documents_returned: int
    index_used: bool
    query_filter: Dict[str, Any]
    memory_usage_mb: float
    timestamp: str

@dataclass
class PipelineStageMetrics:
    """Container for ATA pipeline stage metrics"""
    stage_name: str
    duration_ms: float
    input_count: int
    output_count: int
    success_rate: float
    error_count: int
    memory_usage_mb: float
    sub_operations: List[PerformanceMetrics] = field(default_factory=list)

class PerformanceProfiler:
    """
    Comprehensive performance profiler for ATA pipeline analysis
    """
    
    def __init__(self, enable_memory_tracking: bool = True):
        self.enable_memory_tracking = enable_memory_tracking
        self.metrics: List[PerformanceMetrics] = []
        self.database_metrics: List[DatabaseMetrics] = []
        self.pipeline_stages: List[PipelineStageMetrics] = []
        self.session_start_time = time.time()
        self.session_id = f"ata_session_{int(self.session_start_time)}"
        
        # Thread-safe storage
        self._lock = threading.Lock()
        
        # Memory tracking
        if self.enable_memory_tracking:
            tracemalloc.start()
        
        # CPU monitoring
        if PSUTIL_AVAILABLE:
            self.process = psutil.Process()
        else:
            self.process = None
        
        self.logger = logging.getLogger(__name__)
        
    def get_current_memory_mb(self) -> float:
        """Get current memory usage in MB"""
        if self.enable_memory_tracking:
            current, peak = tracemalloc.get_traced_memory()
            return current / 1024 / 1024
        elif PSUTIL_AVAILABLE and self.process:
            return self.process.memory_info().rss / 1024 / 1024
        else:
            # Fallback when psutil not available
            return 0.0
    
    def get_cpu_percent(self) -> float:
        """Get current CPU usage percentage"""
        if PSUTIL_AVAILABLE and self.process:
            try:
                return self.process.cpu_percent()
            except:
                return 0.0
        else:
            # Fallback when psutil not available
            return 0.0
    
    @contextmanager
    def timer(self, operation_name: str, metadata: Optional[Dict[str, Any]] = None):
        """
        Context manager for timing operations
        
        Usage:
            with profiler.timer("vtc_fetch", {"date": "2025-06-24"}):
                # operation code here
                pass
        """
        metadata = metadata or {}
        start_time = time.time()
        memory_start = self.get_current_memory_mb()
        thread_id = threading.current_thread().name
        process_id = os.getpid()
        success = True
        error_message = ""
        
        try:
            yield
        except Exception as e:
            success = False
            error_message = str(e)
            raise
        finally:
            end_time = time.time()
            memory_end = self.get_current_memory_mb()
            memory_peak = max(memory_start, memory_end)
            cpu_percent = self.get_cpu_percent()
            duration_ms = (end_time - start_time) * 1000
            
            metrics = PerformanceMetrics(
                operation_name=operation_name,
                start_time=start_time,
                end_time=end_time,
                duration_ms=duration_ms,
                memory_start_mb=memory_start,
                memory_end_mb=memory_end,
                memory_peak_mb=memory_peak,
                cpu_percent=cpu_percent,
                thread_id=thread_id,
                process_id=process_id,
                success=success,
                error_message=error_message,
                metadata=metadata
            )
            
            with self._lock:
                self.metrics.append(metrics)
    
    def record_database_operation(self, 
                                query_type: str, 
                                collection: str,
                                duration_ms: float,
                                documents_scanned: int = 0,
                                documents_returned: int = 0,
                                index_used: bool = False,
                                query_filter: Optional[Dict[str, Any]] = None):
        """Record database operation metrics"""
        
        metrics = DatabaseMetrics(
            query_type=query_type,
            collection=collection,
            query_duration_ms=duration_ms,
            documents_scanned=documents_scanned,
            documents_returned=documents_returned,
            index_used=index_used,
            query_filter=query_filter or {},
            memory_usage_mb=self.get_current_memory_mb(),
            timestamp=datetime.now(timezone.utc).isoformat()
        )
        
        with self._lock:
            self.database_metrics.append(metrics)
    
    def record_pipeline_stage(self,
                            stage_name: str,
                            duration_ms: float,
                            input_count: int,
                            output_count: int,
                            success_rate: float,
                            error_count: int = 0,
                            sub_operations: Optional[List[PerformanceMetrics]] = None):
        """Record pipeline stage metrics"""
        
        stage_metrics = PipelineStageMetrics(
            stage_name=stage_name,
            duration_ms=duration_ms,
            input_count=input_count,
            output_count=output_count,
            success_rate=success_rate,
            error_count=error_count,
            memory_usage_mb=self.get_current_memory_mb(),
            sub_operations=sub_operations or []
        )
        
        with self._lock:
            self.pipeline_stages.append(stage_metrics)
    
    def get_operation_statistics(self, operation_name: str) -> Dict[str, Any]:
        """Get statistical analysis for a specific operation"""
        operation_metrics = [m for m in self.metrics if m.operation_name == operation_name]
        
        if not operation_metrics:
            return {"error": f"No metrics found for operation: {operation_name}"}
        
        durations = [m.duration_ms for m in operation_metrics]
        memory_usage = [m.memory_peak_mb for m in operation_metrics]
        success_count = sum(1 for m in operation_metrics if m.success)
        
        return {
            "operation_name": operation_name,
            "total_executions": len(operation_metrics),
            "success_count": success_count,
            "failure_count": len(operation_metrics) - success_count,
            "success_rate": success_count / len(operation_metrics) * 100,
            "duration_stats": {
                "mean_ms": statistics.mean(durations),
                "median_ms": statistics.median(durations),
                "min_ms": min(durations),
                "max_ms": max(durations),
                "std_dev_ms": statistics.stdev(durations) if len(durations) > 1 else 0,
                "p95_ms": self._percentile(durations, 95),
                "p99_ms": self._percentile(durations, 99)
            },
            "memory_stats": {
                "mean_mb": statistics.mean(memory_usage),
                "peak_mb": max(memory_usage),
                "min_mb": min(memory_usage)
            }
        }
    
    def _percentile(self, data: List[float], percentile: int) -> float:
        """Calculate percentile value"""
        if not data:
            return 0.0
        sorted_data = sorted(data)
        index = (percentile / 100) * (len(sorted_data) - 1)
        if index.is_integer():
            return sorted_data[int(index)]
        else:
            lower = sorted_data[int(index)]
            upper = sorted_data[int(index) + 1]
            return lower + (upper - lower) * (index - int(index))
    
    def get_database_statistics(self) -> Dict[str, Any]:
        """Get comprehensive database performance statistics"""
        if not self.database_metrics:
            return {"message": "No database metrics recorded"}
        
        total_queries = len(self.database_metrics)
        total_duration = sum(m.query_duration_ms for m in self.database_metrics)
        total_documents_scanned = sum(m.documents_scanned for m in self.database_metrics)
        total_documents_returned = sum(m.documents_returned for m in self.database_metrics)
        
        # Group by collection
        collection_stats = {}
        for metric in self.database_metrics:
            if metric.collection not in collection_stats:
                collection_stats[metric.collection] = {
                    "query_count": 0,
                    "total_duration_ms": 0,
                    "documents_scanned": 0,
                    "documents_returned": 0,
                    "index_usage": 0
                }
            
            stats = collection_stats[metric.collection]
            stats["query_count"] += 1
            stats["total_duration_ms"] += metric.query_duration_ms
            stats["documents_scanned"] += metric.documents_scanned
            stats["documents_returned"] += metric.documents_returned
            if metric.index_used:
                stats["index_usage"] += 1
        
        # Calculate averages
        for collection, stats in collection_stats.items():
            stats["avg_duration_ms"] = stats["total_duration_ms"] / stats["query_count"]
            stats["index_usage_percent"] = (stats["index_usage"] / stats["query_count"]) * 100
            stats["scan_efficiency"] = (stats["documents_returned"] / max(stats["documents_scanned"], 1)) * 100
        
        return {
            "summary": {
                "total_queries": total_queries,
                "total_duration_ms": total_duration,
                "avg_query_duration_ms": total_duration / total_queries,
                "total_documents_scanned": total_documents_scanned,
                "total_documents_returned": total_documents_returned,
                "overall_efficiency": (total_documents_returned / max(total_documents_scanned, 1)) * 100
            },
            "by_collection": collection_stats
        }
    
    def get_pipeline_statistics(self) -> Dict[str, Any]:
        """Get pipeline stage performance statistics"""
        if not self.pipeline_stages:
            return {"message": "No pipeline metrics recorded"}
        
        total_duration = sum(s.duration_ms for s in self.pipeline_stages)
        
        stage_stats = {}
        for stage in self.pipeline_stages:
            stage_stats[stage.stage_name] = {
                "duration_ms": stage.duration_ms,
                "duration_percent": (stage.duration_ms / total_duration) * 100,
                "input_count": stage.input_count,
                "output_count": stage.output_count,
                "success_rate": stage.success_rate,
                "error_count": stage.error_count,
                "memory_usage_mb": stage.memory_usage_mb,
                "throughput_per_second": stage.output_count / (stage.duration_ms / 1000) if stage.duration_ms > 0 else 0
            }
        
        return {
            "total_pipeline_duration_ms": total_duration,
            "stage_breakdown": stage_stats,
            "bottlenecks": sorted(stage_stats.items(), key=lambda x: x[1]["duration_ms"], reverse=True)[:3]
        }
    
    def generate_comprehensive_report(self) -> Dict[str, Any]:
        """Generate comprehensive performance report"""
        session_duration = time.time() - self.session_start_time
        
        # Get unique operation names
        unique_operations = list(set(m.operation_name for m in self.metrics))
        
        return {
            "session_info": {
                "session_id": self.session_id,
                "start_time": datetime.fromtimestamp(self.session_start_time, timezone.utc).isoformat(),
                "duration_seconds": session_duration,
                "total_operations": len(self.metrics),
                "unique_operation_types": len(unique_operations)
            },
            "operation_statistics": {op: self.get_operation_statistics(op) for op in unique_operations},
            "database_performance": self.get_database_statistics(),
            "pipeline_performance": self.get_pipeline_statistics(),
            "resource_usage": {
                "peak_memory_mb": max((m.memory_peak_mb for m in self.metrics), default=0),
                "current_memory_mb": self.get_current_memory_mb(),
                "cpu_usage_percent": self.get_cpu_percent()
            }
        }
    
    def save_performance_report(self, output_dir: str = "logs/performance") -> str:
        """Save comprehensive performance report to JSON file"""
        os.makedirs(output_dir, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"ata_performance_report_{timestamp}.json"
        filepath = os.path.join(output_dir, filename)
        
        report = self.generate_comprehensive_report()
        
        # Add raw metrics for detailed analysis
        report["raw_metrics"] = {
            "operations": [asdict(m) for m in self.metrics],
            "database_queries": [asdict(m) for m in self.database_metrics],
            "pipeline_stages": [asdict(m) for m in self.pipeline_stages]
        }
        
        with open(filepath, 'w') as f:
            json.dump(report, f, indent=2, default=str)
        
        self.logger.info(f"Performance report saved to: {filepath}")
        return filepath
    
    def save_csv_summary(self, output_dir: str = "logs/performance") -> str:
        """Save performance summary in CSV format for easy analysis"""
        import csv
        
        os.makedirs(output_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"ata_performance_summary_{timestamp}.csv"
        filepath = os.path.join(output_dir, filename)
        
        with open(filepath, 'w', newline='') as csvfile:
            writer = csv.writer(csvfile)
            
            # Header
            writer.writerow([
                'Operation', 'Duration_MS', 'Memory_MB', 'CPU_Percent', 
                'Success', 'Thread_ID', 'Timestamp'
            ])
            
            # Data rows
            for metric in self.metrics:
                writer.writerow([
                    metric.operation_name,
                    metric.duration_ms,
                    metric.memory_peak_mb,
                    metric.cpu_percent,
                    metric.success,
                    metric.thread_id,
                    datetime.fromtimestamp(metric.start_time).isoformat()
                ])
        
        self.logger.info(f"Performance CSV saved to: {filepath}")
        return filepath
    
    def reset(self):
        """Reset all metrics for a new profiling session"""
        with self._lock:
            self.metrics.clear()
            self.database_metrics.clear()
            self.pipeline_stages.clear()
            self.session_start_time = time.time()
            self.session_id = f"ata_session_{int(self.session_start_time)}"

# Global profiler instance
_global_profiler: Optional[PerformanceProfiler] = None

def get_profiler() -> PerformanceProfiler:
    """Get or create global profiler instance"""
    global _global_profiler
    if _global_profiler is None:
        _global_profiler = PerformanceProfiler()
    return _global_profiler

def profile_operation(operation_name: str, metadata: Optional[Dict[str, Any]] = None):
    """Decorator for profiling function execution"""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            profiler = get_profiler()
            with profiler.timer(operation_name, metadata):
                return func(*args, **kwargs)
        return wrapper
    return decorator

def profile_database_query(collection: str, query_type: str = "find"):
    """Decorator for profiling database queries"""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            profiler = get_profiler()
            start_time = time.time()
            
            try:
                result = func(*args, **kwargs)
                duration_ms = (time.time() - start_time) * 1000
                
                # Try to extract result count
                doc_count = 0
                if hasattr(result, '__len__'):
                    doc_count = len(result)
                elif hasattr(result, 'count'):
                    doc_count = result.count()
                
                profiler.record_database_operation(
                    query_type=query_type,
                    collection=collection,
                    duration_ms=duration_ms,
                    documents_returned=doc_count
                )
                
                return result
            except Exception as e:
                duration_ms = (time.time() - start_time) * 1000
                profiler.record_database_operation(
                    query_type=query_type,
                    collection=collection,
                    duration_ms=duration_ms,
                    documents_returned=0
                )
                raise
        return wrapper
    return decorator

def track_bulk_operation_memory(operation_name: str, 
                               data_size: int,
                               optimization_factor: int,
                               memory_before_mb: float,
                               memory_after_mb: float):
    """Track memory usage for bulk operations"""
    profiler = get_profiler()
    
    # Record the bulk operation as a special metric
    metrics = PerformanceMetrics(
        operation_name=f"bulk_{operation_name}",
        start_time=time.time(),
        end_time=time.time(),
        duration_ms=0,  # Duration tracked separately
        memory_start_mb=memory_before_mb,
        memory_end_mb=memory_after_mb,
        memory_peak_mb=memory_after_mb,
        cpu_percent=0,
        thread_id=threading.current_thread().name,
        process_id=os.getpid(),
        success=True,
        error_message="",
        metadata={
            "data_size": data_size,
            "optimization_factor": optimization_factor,
            "memory_delta_mb": memory_after_mb - memory_before_mb,
            "bulk_operation": True
        }
    )
    
    with profiler._lock:
        profiler.metrics.append(metrics)