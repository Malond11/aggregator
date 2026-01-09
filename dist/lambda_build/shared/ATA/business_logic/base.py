"""
Base interfaces for business logic modules.

This module defines abstract base classes that all feature-specific business
logic modules must implement to ensure consistent interfaces across the
pipeline architecture.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional

from src.utils.logger import logger


class BaseMetricsCalculator(ABC):
    """Base interface for all metrics calculators."""
    
    def __init__(self):
        """
        Initialize the metrics calculator.
        """
        self.logger = logger or powertools_logger
    
    @abstractmethod
    def calculate_metrics(self, **kwargs) -> Dict[str, Any]:
        """
        Calculate feature-specific metrics.
        
        Args:
            **kwargs: Input parameters specific to the feature
            
        Returns:
            Dictionary containing calculated metrics
        """
        pass


class BaseDecisionEngine(ABC):
    """Base interface for all decision engines."""
    
    def __init__(self):
        """
        Initialize the decision engine.
        """
        self.logger = logger or powertools_logger
    
    @abstractmethod
    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Make feature-specific decision based on metrics.
        
        Args:
            **kwargs: Input parameters including metrics and configuration
            
        Returns:
            Dictionary containing decision result with standard format:
            {
                "decision": "Go" | "No Go",
                "parameters": {...},  # Feature-specific parameters
                "metadata": {...}     # Additional decision metadata
            }
        """
        pass


class BaseDataProcessor(ABC):
    """Base interface for data processors (optional)."""
    
    def __init__(self, logger: None = None):
        """
        Initialize the data processor.
        
        Args:
            logger: Logger instance for data processing logging
        """
        self.logger = logger or powertools_logger
    
    @abstractmethod
    def process_data(self, **kwargs) -> Dict[str, Any]:
        """
        Process feature-specific data.
        
        Args:
            **kwargs: Input parameters specific to the feature
            
        Returns:
            Dictionary containing processed data
        """
        pass