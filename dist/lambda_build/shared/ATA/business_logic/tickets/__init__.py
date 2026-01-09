"""
Tickets Analysis Module

Provides analysis of customer support ticket data to determine if new software versions 
cause an increase in customer support tickets. Uses a 1% absolute difference threshold
for Go/No Go decisions.
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import TicketsMetricsCalculator
from .decision_engine import TicketsDecisionEngine

__all__ = ['TicketsMetricsCalculator', 'TicketsDecisionEngine']