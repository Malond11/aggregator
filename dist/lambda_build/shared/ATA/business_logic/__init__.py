"""
Business Logic Layer for ATA Analysis

This layer contains the core analytical algorithms, metrics calculations,
and decision-making logic for different types of automated threshold analysis.

The business logic is organized by feature type:
- legacy: Original 3-sigma ATA analysis
- cir: Call-In Rate analysis
- speedtest: Internet Speed Test analysis
"""


from src.utils.logger import logger as powertools_logger
# Base interfaces
from .base import BaseMetricsCalculator, BaseDecisionEngine, BaseDataProcessor

# Legacy modules (original ATA logic)
from .legacy import DataProcessor, MetricsCalculator, DecisionEngine

# CIR modules
from .cir import CirMetricsCalculator, CirDecisionEngine

# Speedtest modules  
from .speed_test import SpeedTestMetricsCalculator, SpeedTestDecisionEngine

# Tickets modules
from .tickets import TicketsMetricsCalculator, TicketsDecisionEngine

# Crashes modules
from .crashes import CrashesMetricsCalculator, CrashesDecisionEngine

# Truckroll modules
from .truckroll import TruckrollMetricsCalculator, TruckrollDecisionEngine

# XfinityWifi_Tonnage modules
from .XfinityWifi_Tonnage import XfinityWifiTonnageMetricsCalculator, XfinityWifiTonnageDecisionEngine

__all__ = [
    # Base interfaces
    'BaseMetricsCalculator',
    'BaseDecisionEngine', 
    'BaseDataProcessor',
    
    # Legacy modules
    'DataProcessor',
    'MetricsCalculator', 
    'DecisionEngine',
    
    # CIR modules
    'CirMetricsCalculator',
    'CirDecisionEngine',
    
    # Speedtest modules
    'SpeedtestMetricsCalculator',
    'SpeedtestDecisionEngine',
    
    # Tickets modules
    'TicketsMetricsCalculator',
    'TicketsDecisionEngine',
    
    # Crashes modules
    'CrashesMetricsCalculator',
    'CrashesDecisionEngine',
    
    # Truckroll modules
    'TruckrollMetricsCalculator',
    'TruckrollDecisionEngine',
    
    # XfinityWifi_Tonnage modules
    'XfinityWifiTonnageMetricsCalculator',
    'XfinityWifiTonnageDecisionEngine'
]
