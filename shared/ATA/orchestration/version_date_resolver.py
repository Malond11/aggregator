"""
Version Date Resolver for VTC entries.

This module provides utilities to extract and resolve version-specific dates
from VTC entries, with fallback to compare_date for backward compatibility.
"""

from datetime import datetime
from typing import Dict, Any, Optional
import logging

logger = logging.getLogger(__name__)


class VersionDateResolver:
    """Resolves version-specific dates from VTC entries."""

    @staticmethod
    def resolve_dates(vtc_entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
        """
        Extract and validate version dates from VTC entry.
        Falls back to compare_date if version dates are missing.

        Args:
            vtc_entry: VTC entry containing date fields

        Returns:
            Dict with resolved dates:
                - base_version_date: Date for base version analysis
                - compare_version_date: Date for compare version analysis
                - compare_date: Original compare date (for compatibility)
        """
        if not vtc_entry:
            logger.warning("Empty VTC entry provided to VersionDateResolver")
            return {
                'base_version_date': None,
                'compare_version_date': None,
                'compare_date': None
            }

        # Debug logging to see what's in VTC entry
        logger.info(f"🔍 DEBUG VTC fields: base_version_date={vtc_entry.get('base_version_date')}, "
                   f"compare_version_date={vtc_entry.get('compare_version_date')}, "
                   f"compare_date={vtc_entry.get('compare_date')}")

        # Extract dates with fallback logic
        compare_date = vtc_entry.get('compare_date')
        base_version_date = vtc_entry.get('base_version_date', compare_date)
        compare_version_date = vtc_entry.get('compare_version_date', compare_date)

        # Log resolution details
        if base_version_date != compare_date or compare_version_date != compare_date:
            logger.info(
                f"Using version-specific dates - "
                f"base: {base_version_date}, "
                f"compare: {compare_version_date}, "
                f"fallback: {compare_date}"
            )
        else:
            logger.debug(f"Using compare_date {compare_date} for all versions (fallback mode)")

        return {
            'base_version_date': base_version_date,
            'compare_version_date': compare_version_date,
            'compare_date': compare_date
        }

    @staticmethod
    def parse_date(date_str: Optional[str]) -> Optional[datetime]:
        """
        Parse date string to datetime object.

        Args:
            date_str: Date string in format 'YYYY-MM-DD'

        Returns:
            datetime object or None if parsing fails
        """
        if not date_str:
            return None

        try:
            return datetime.strptime(date_str, '%Y-%m-%d')
        except (ValueError, TypeError) as e:
            logger.warning(f"Failed to parse date '{date_str}': {e}")
            return None