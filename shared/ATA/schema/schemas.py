"""
ATA Universal Schema Models

Pydantic models defining the standard ATA output schema.
These models provide type safety and validation for the Universal Schema Reconstructor.
"""

from typing import Optional, List, Dict, Any, Union
from datetime import datetime
from pydantic import BaseModel, Field, validator
import numpy as np


class ATAMetrics(BaseModel):
    """Standard ATA metrics structure."""

    # Required comparison metrics
    base_device_count: int = Field(default=0, description="Base version device count")
    compare_device_count: int = Field(default=0, description="Compare version device count")
    metrics_percentage: float = Field(default=0.0, description="Percentage change from base to compare")
    base_percentage: float = Field(default=0.0, description="Base version percentage")
    compare_percentage: float = Field(default=0.0, description="Compare version percentage")

    # Statistical analysis fields
    base_moving_average: float = Field(default=0.0, description="Base version moving average")
    base_standard_deviation: float = Field(default=0.0, description="Base version standard deviation")

    # Decision fields
    decision: str = Field(default="Go", description="Go/No Go decision")
    tickets: str = Field(default="n/a", description="Associated tickets")

    # Optional fields for compatibility
    moving_average: Optional[float] = Field(default=0.0, description="Legacy moving average field")
    std_dev: Optional[float] = Field(default=0.0, description="Legacy standard deviation field")
    impact_score: Optional[float] = Field(default=0.0, description="Impact score for prioritization")

    # Additional metrics for specific features
    base_count_by_occurance: Optional[int] = Field(default=0)
    compare_count_by_occurance: Optional[int] = Field(default=0)
    base_reboot_perc_by_occurance: Optional[float] = Field(default=0.0)
    compare_reboot_perc_by_occurance: Optional[float] = Field(default=0.0)

    @validator('*', pre=True)
    def convert_numpy_types(cls, v):
        """Convert numpy types to Python native types."""
        if isinstance(v, (np.integer, np.int64)):
            return int(v)
        elif isinstance(v, (np.float64, np.floating)):
            return float(v)
        elif isinstance(v, np.ndarray):
            return v.tolist()
        return v

    @validator('decision')
    def normalize_decision(cls, v):
        """Normalize decision values."""
        if v and v.lower() in ['no go', 'no_go', 'nogo']:
            return 'No Go'
        elif v and v.lower() in ['go', 'pass']:
            return 'Go'
        return v or 'Go'

    class Config:
        extra = 'allow'  # Allow additional fields for feature-specific metrics


class ATAParameter(BaseModel):
    """Hierarchical parameter structure supporting nested levels."""

    parameter: str = Field(..., description="Parameter name/identifier")
    metrics: ATAMetrics = Field(..., description="Metrics for this parameter")

    # Nested levels (optional, recursive)
    levelone: Optional[List['ATAParameter']] = Field(default=None, description="Level 1 nested parameters")
    leveltwo: Optional[List['ATAParameter']] = Field(default=None, description="Level 2 nested parameters")
    levelthree: Optional[List['ATAParameter']] = Field(default=None, description="Level 3 nested parameters")
    levelfour: Optional[List['ATAParameter']] = Field(default=None, description="Level 4 nested parameters")
    levelfive: Optional[List['ATAParameter']] = Field(default=None, description="Level 5 nested parameters")

    @validator('levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive', pre=True)
    def ensure_list(cls, v):
        """Ensure level fields are lists or None."""
        if v is None or v == []:
            return None
        if not isinstance(v, list):
            return [v]
        return v if v else None

    def has_children(self) -> bool:
        """Check if this parameter has any nested children."""
        return any([
            self.levelone,
            self.leveltwo,
            self.levelthree,
            self.levelfour,
            self.levelfive
        ])

    def get_level(self, level: int) -> Optional[List['ATAParameter']]:
        """Get parameters at a specific level (1-5)."""
        level_map = {
            1: self.levelone,
            2: self.leveltwo,
            3: self.levelthree,
            4: self.levelfour,
            5: self.levelfive
        }
        return level_map.get(level)

    class Config:
        extra = 'forbid'  # Strict mode for parameter structure


# Enable forward references for recursive model
ATAParameter.model_rebuild()


class ATAAttributes(BaseModel):
    """Standard ATA attributes structure."""

    # Required fields
    base_image_name: str = Field(..., description="Base version image name")
    compare_image_name: str = Field(..., description="Compare version image name")
    model: str = Field(..., description="Device model")
    base_version: str = Field(..., description="Base firmware version")
    compare_version: str = Field(..., description="Compare firmware version")
    cmts_type: str = Field(default="", description="CMTS type")
    partner: str = Field(..., description="Partner name")
    region: str = Field(default="", description="Region")
    division: str = Field(default="", description="Division")
    tenure: str = Field(default="", description="Tenure")
    base_total_count: int = Field(..., description="Total base device count")
    compare_total_count: int = Field(..., description="Total compare device count")

    # Optional fields
    xconf_group: Optional[str] = Field(default="", description="XConf group")
    platform: Optional[str] = Field(default="", description="Platform (rdkb/rdkv)")
    processing_method: Optional[str] = Field(default="universal", description="Processing method used")

    @validator('base_total_count', 'compare_total_count', pre=True)
    def convert_counts(cls, v):
        """Convert counts to integers."""
        if isinstance(v, (np.integer, np.int64)):
            return int(v)
        return int(v) if v else 0

    class Config:
        extra = 'allow'  # Allow additional attributes


class ATAResult(BaseModel):
    """Complete ATA result document structure."""

    # Required top-level fields
    created_date: datetime = Field(default_factory=datetime.now, description="Document creation date")
    timestamp: int = Field(default_factory=lambda: int(datetime.now().timestamp() * 1000), description="Timestamp in milliseconds")
    rdk_type: str = Field(..., description="RDK type (rdkb/rdkv)")
    xconf_group: str = Field(..., description="XConf group")
    tenant_id: str = Field(default="comcast", description="Tenant identifier")
    feature: str = Field(..., description="Feature name")
    metrics_date: datetime = Field(..., description="Metrics date")
    run_id: str = Field(default="", description="Run identifier")

    # Complex structures
    attributes: ATAAttributes = Field(..., description="Version and device attributes")
    parameters: Dict[str, Union[ATAParameter, Dict]] = Field(..., description="Feature parameters and metrics")

    # Optional fields
    error: Optional[str] = Field(default=None, description="Error message if processing failed")

    def to_mongodb_doc(self) -> Dict[str, Any]:
        """Convert to MongoDB-compatible document."""
        doc = self.dict(exclude_none=True)

        # Convert datetime objects for MongoDB
        if isinstance(doc.get('created_date'), datetime):
            doc['created_date'] = doc['created_date']
        if isinstance(doc.get('metrics_date'), datetime):
            doc['metrics_date'] = doc['metrics_date']

        # Ensure timestamp is long integer
        doc['timestamp'] = int(doc.get('timestamp', datetime.now().timestamp() * 1000))

        return doc

    class Config:
        extra = 'allow'  # Allow additional fields for extensibility
        json_encoders = {
            datetime: lambda v: v.isoformat(),
            np.integer: lambda v: int(v),
            np.floating: lambda v: float(v),
            np.ndarray: lambda v: v.tolist()
        }


# Input schema models for transformation

class InputMetrics(BaseModel):
    """Input metrics that may have different field names."""

    # Flexible field names with aliases
    device_count: Optional[int] = Field(None, alias='device_reported')
    total_reported: Optional[int] = None
    metrics_percentage: Optional[float] = None
    metrics_average: Optional[float] = None
    metrics_sum: Optional[float] = None

    # Percentile fields
    metrics_25_percentile: Optional[float] = None
    metrics_50_percentile: Optional[float] = None
    metrics_75_percentile: Optional[float] = None
    metrics_90_percentile: Optional[float] = None
    metrics_95_percentile: Optional[float] = None
    metrics_99_percentile: Optional[float] = None

    # Legacy fields
    count: Optional[int] = None
    all_fields: Optional[str] = None
    code: Optional[str] = None

    # Analysis result fields
    base_affected_count: Optional[int] = None
    compare_affected_count: Optional[int] = None
    base_metrics: Optional[float] = None
    compare_metrics: Optional[float] = None
    percentage_diff: Optional[float] = None
    moving_average: Optional[float] = None
    std_dev: Optional[float] = None
    decision: Optional[str] = None
    tickets: Optional[str] = None

    class Config:
        extra = 'allow'
        allow_population_by_field_name = True


class FlatParameter(BaseModel):
    """Flat parameter structure from analysis results."""

    metric_path: Optional[str] = Field(None, description="Hierarchical path like 'crashes/process_1234'")
    parameter: Optional[str] = Field(None, description="Parameter name")
    marker: Optional[str] = Field(None, description="Marker identifier")
    hierarchy_level: Optional[int] = Field(None, description="Depth in hierarchy (0-5)")

    # Include all possible metric fields
    metrics: Optional[Union[InputMetrics, Dict[str, Any]]] = None

    # Direct metric fields (when not nested under 'metrics')
    base_device_count: Optional[int] = None
    compare_device_count: Optional[int] = None
    base_percentage: Optional[float] = None
    compare_percentage: Optional[float] = None
    metrics_percentage: Optional[float] = None
    base_moving_average: Optional[float] = None
    base_standard_deviation: Optional[float] = None
    decision: Optional[str] = None
    tickets: Optional[str] = None

    class Config:
        extra = 'allow'