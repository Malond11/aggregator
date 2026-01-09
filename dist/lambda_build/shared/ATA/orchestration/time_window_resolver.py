"""
Time Window Resolver for ATA Configuration Backward Compatibility

This module provides backward compatibility for converting legacy single time_window
configurations to the new split windows format (affected_device_count_window and
statistical_analysis_window).

The resolver intelligently converts based on release type:
- Pre-release: Legacy time_window becomes affected_device_count_window
- Post-release: Legacy time_window becomes statistical_analysis_window

Author: ATA Team
Date: 2025-08-04
"""

import logging
from typing import Dict, Tuple, Any, Optional

logger = logging.getLogger(__name__)


class TimeWindowResolver:
    """
    Resolves time window configurations for backward compatibility.
    
    Handles conversion from legacy single time_window format to modern
    split windows format based on release type and configuration context.
    """
    
    # Default values for new format
    DEFAULT_PRE_RELEASE_STATISTICAL_WINDOW = 15
    DEFAULT_POST_RELEASE_AFFECTED_DEVICE_WINDOW = 1
    
    # Fallback defaults if no configuration is provided
    FALLBACK_AFFECTED_DEVICE_WINDOW = 60
    FALLBACK_STATISTICAL_WINDOW = 15
    
    @classmethod
    def resolve_time_windows(
        cls,
        configuration: Dict[str, Any],
        release_type: Optional[str] = None,
        vtc_metadata: Optional[Dict[str, Any]] = None
    ) -> Tuple[int, int]:
        """
        Resolve time windows from configuration, handling both old and new formats.
        
        Args:
            configuration: Pipeline configuration dictionary
            release_type: Release type ('pre', 'post', etc.). If None, attempts to derive from vtc_metadata
            vtc_metadata: VTC metadata dictionary for release type detection
            
        Returns:
            Tuple[int, int]: (affected_device_count_window, statistical_analysis_window)
            
        Raises:
            ValueError: If configuration is invalid or missing required fields
        """
        if not isinstance(configuration, dict):
            logger.error("Configuration must be a dictionary")
            raise ValueError("Configuration must be a dictionary")
            
        # Determine release type if not provided
        resolved_release_type = cls._determine_release_type(release_type, vtc_metadata)
        
        # Check if new format is already present
        if cls._has_new_format(configuration):
            return cls._extract_new_format(configuration)
            
        # Check if legacy format is present
        if cls._has_legacy_format(configuration):
            return cls._convert_legacy_format(configuration, resolved_release_type)
            
        # No time window configuration found - use fallbacks
        logger.warning(
            "No time window configuration found. Using fallback defaults: "
            f"affected_device_count_window={cls.FALLBACK_AFFECTED_DEVICE_WINDOW}, "
            f"statistical_analysis_window={cls.FALLBACK_STATISTICAL_WINDOW}"
        )
        return cls.FALLBACK_AFFECTED_DEVICE_WINDOW, cls.FALLBACK_STATISTICAL_WINDOW
    
    @classmethod
    def _determine_release_type(
        cls,
        release_type: Optional[str],
        vtc_metadata: Optional[Dict[str, Any]]
    ) -> str:
        """
        Determine release type from explicit parameter or VTC metadata.
        
        Args:
            release_type: Explicit release type if provided
            vtc_metadata: VTC metadata for release type extraction
            
        Returns:
            str: Resolved release type ('pre' or 'post')
        """
        # Use explicit release type if provided
        if release_type:
            normalized_type = release_type.lower().strip()
            if normalized_type in ['pre', 'pre-release', 'prerelease']:
                return 'pre'
            elif normalized_type in ['post', 'post-release', 'postrelease', 'production']:
                return 'post'
            else:
                logger.warning(f"Unknown release type '{release_type}', defaulting to 'pre'")
                return 'pre'
        
        # Try to extract from VTC metadata
        if vtc_metadata and isinstance(vtc_metadata, dict):
            vtc_release_type = vtc_metadata.get('release_type', '').lower().strip()
            if 'pre' in vtc_release_type:
                return 'pre'
            elif 'post' in vtc_release_type or 'prod' in vtc_release_type:
                return 'post'
        
        # Default to pre-release for safety (more conservative analysis)
        logger.info("Unable to determine release type, defaulting to 'pre' for conservative analysis")
        return 'pre'
    
    @classmethod
    def _has_new_format(cls, configuration: Dict[str, Any]) -> bool:
        """Check if configuration uses new split windows format."""
        decision_engine = configuration.get('decision_engine', {})
        return (
            'affected_device_count_window' in decision_engine and
            'statistical_analysis_window' in decision_engine
        )
    
    @classmethod
    def _has_legacy_format(cls, configuration: Dict[str, Any]) -> bool:
        """Check if configuration uses legacy single time_window format."""
        decision_engine = configuration.get('decision_engine', {})
        return 'time_window' in decision_engine
    
    @classmethod
    def _extract_new_format(cls, configuration: Dict[str, Any]) -> Tuple[int, int]:
        """
        Extract time windows from new format configuration.
        
        Args:
            configuration: Configuration with new format
            
        Returns:
            Tuple[int, int]: (affected_device_count_window, statistical_analysis_window)
            
        Raises:
            ValueError: If window values are invalid
        """
        decision_engine = configuration['decision_engine']
        
        try:
            affected_window = int(decision_engine['affected_device_count_window'])
            statistical_window = int(decision_engine['statistical_analysis_window'])
            
            if affected_window <= 0 or statistical_window <= 0:
                raise ValueError("Time windows must be positive integers")
                
            logger.debug(
                f"Using new format windows: affected_device_count_window={affected_window}, "
                f"statistical_analysis_window={statistical_window}"
            )
            
            return affected_window, statistical_window
            
        except (ValueError, TypeError) as e:
            logger.error(f"Invalid time window values in new format: {e}")
            raise ValueError(f"Invalid time window values: {e}")
    
    @classmethod
    def _convert_legacy_format(
        cls,
        configuration: Dict[str, Any],
        release_type: str
    ) -> Tuple[int, int]:
        """
        Convert legacy single time_window to new split format.
        
        Args:
            configuration: Configuration with legacy format
            release_type: Release type for conversion logic
            
        Returns:
            Tuple[int, int]: (affected_device_count_window, statistical_analysis_window)
            
        Raises:
            ValueError: If legacy time_window value is invalid
        """
        decision_engine = configuration['decision_engine']
        
        try:
            legacy_window = int(decision_engine['time_window'])
            
            if legacy_window <= 0:
                raise ValueError("Legacy time_window must be a positive integer")
                
        except (ValueError, TypeError) as e:
            logger.error(f"Invalid legacy time_window value: {e}")
            raise ValueError(f"Invalid legacy time_window value: {e}")
        
        # Convert based on release type
        if release_type == 'pre':
            # Pre-release: legacy window becomes affected device count window
            affected_window = legacy_window
            statistical_window = cls.DEFAULT_PRE_RELEASE_STATISTICAL_WINDOW
            
            logger.info(
                f"Converting legacy time_window={legacy_window} for pre-release: "
                f"affected_device_count_window={affected_window}, "
                f"statistical_analysis_window={statistical_window}"
            )
            
        else:  # post-release
            # Post-release: legacy window becomes statistical analysis window
            affected_window = cls.DEFAULT_POST_RELEASE_AFFECTED_DEVICE_WINDOW
            statistical_window = legacy_window
            
            logger.info(
                f"Converting legacy time_window={legacy_window} for post-release: "
                f"affected_device_count_window={affected_window}, "
                f"statistical_analysis_window={statistical_window}"
            )
        
        return affected_window, statistical_window
    
    @staticmethod
    def resolve_from_mode_config(
        mode_config: Dict[str, Any], 
        release_type: str, 
        logger: Optional[Any] = None
    ) -> Tuple[int, int]:
        """
        Resolve time windows from a specific mode configuration.
        
        This method is used by pipeline_engine to extract time windows from
        individual mode configurations within the decision_modes structure.
        
        Args:
            mode_config: Configuration for a specific mode (pre/post/default)
                        from decision_modes in pipeline config
            release_type: Release type for conversion logic ('pre' or 'post')
            logger: Optional logger for debugging
            
        Returns:
            Tuple[int, int]: (affected_device_count_window, statistical_analysis_window)
            
        Examples:
            >>> # New format
            >>> config = {
            ...     "algorithm": "simplified",
            ...     "affected_device_count_window": 60,
            ...     "statistical_analysis_window": 15
            ... }
            >>> TimeWindowResolver.resolve_from_mode_config(config, 'pre')
            (60, 15)
            
            >>> # Legacy format for pre-release
            >>> config = {"algorithm": "simplified", "time_window": 60}
            >>> TimeWindowResolver.resolve_from_mode_config(config, 'pre')
            (60, 15)
            
            >>> # Legacy format for post-release
            >>> config = {"algorithm": "3sigma", "time_window": 15}
            >>> TimeWindowResolver.resolve_from_mode_config(config, 'post')
            (1, 15)
        """
        if logger:
            logger.debug(f"Resolving time windows from mode config for release_type='{release_type}'")
        
        # Check for new format first
        if 'affected_device_count_window' in mode_config and 'statistical_analysis_window' in mode_config:
            try:
                affected_window = int(mode_config['affected_device_count_window'])
                statistical_window = int(mode_config['statistical_analysis_window'])
                
                if logger:
                    logger.debug(
                        f"Using new format windows: affected={affected_window}, "
                        f"statistical={statistical_window}"
                    )
                
                return affected_window, statistical_window
                
            except (ValueError, TypeError) as e:
                if logger:
                    logger.error(f"Invalid time window values in new format: {e}")
                # Fall through to legacy check
        
        # Fall back to legacy time_window
        if 'time_window' in mode_config:
            try:
                time_window = int(mode_config['time_window'])
                
                # Convert based on release type
                if release_type == 'pre':
                    # Pre-release: time_window becomes affected_device_count_window
                    affected_window = time_window
                    statistical_window = 15  # Default statistical window for pre-releases
                    
                    if logger:
                        logger.info(
                            f"Converting legacy time_window={time_window} for pre-release: "
                            f"affected={affected_window}, statistical={statistical_window}"
                        )
                else:
                    # Post-release: time_window becomes statistical_analysis_window
                    affected_window = 1  # Default affected window for post-releases
                    statistical_window = time_window
                    
                    if logger:
                        logger.info(
                            f"Converting legacy time_window={time_window} for post-release: "
                            f"affected={affected_window}, statistical={statistical_window}"
                        )
                
                return affected_window, statistical_window
                
            except (ValueError, TypeError) as e:
                if logger:
                    logger.error(f"Invalid legacy time_window value: {e}")
                # Fall through to defaults
        
        # No time window configuration found - use defaults based on release type
        if release_type == 'pre':
            affected_window = 60
            statistical_window = 15
        else:
            affected_window = 1
            statistical_window = 15
            
        if logger:
            logger.warning(
                f"No time window configuration found in mode_config. "
                f"Using defaults for {release_type}: affected={affected_window}, "
                f"statistical={statistical_window}"
            )
        
        return affected_window, statistical_window
    
    @classmethod
    def get_configuration_summary(
        cls,
        configuration: Dict[str, Any],
        release_type: Optional[str] = None,
        vtc_metadata: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Get a summary of the resolved time window configuration.
        
        Args:
            configuration: Pipeline configuration dictionary
            release_type: Release type for conversion context
            vtc_metadata: VTC metadata for additional context
            
        Returns:
            Dict[str, Any]: Summary including resolved windows, format type, and conversion details
        """
        try:
            affected_window, statistical_window = cls.resolve_time_windows(
                configuration, release_type, vtc_metadata
            )
            
            resolved_release_type = cls._determine_release_type(release_type, vtc_metadata)
            
            summary = {
                'affected_device_count_window': affected_window,
                'statistical_analysis_window': statistical_window,
                'release_type': resolved_release_type,
                'format_type': None,
                'conversion_applied': False,
                'legacy_value': None
            }
            
            if cls._has_new_format(configuration):
                summary['format_type'] = 'new_split_format'
                
            elif cls._has_legacy_format(configuration):
                summary['format_type'] = 'legacy_single_format'
                summary['conversion_applied'] = True
                summary['legacy_value'] = configuration['decision_engine']['time_window']
                
            else:
                summary['format_type'] = 'fallback_defaults'
                
            return summary
            
        except Exception as e:
            logger.error(f"Error generating configuration summary: {e}")
            return {
                'error': str(e),
                'affected_device_count_window': cls.FALLBACK_AFFECTED_DEVICE_WINDOW,
                'statistical_analysis_window': cls.FALLBACK_STATISTICAL_WINDOW,
                'release_type': 'unknown',
                'format_type': 'error_fallback'
            }


def resolve_time_windows(
    configuration: Dict[str, Any],
    release_type: Optional[str] = None,
    vtc_metadata: Optional[Dict[str, Any]] = None
) -> Tuple[int, int]:
    """
    Convenience function for resolving time windows.
    
    Args:
        configuration: Pipeline configuration dictionary
        release_type: Release type ('pre', 'post', etc.)
        vtc_metadata: VTC metadata dictionary for release type detection
        
    Returns:
        Tuple[int, int]: (affected_device_count_window, statistical_analysis_window)
    """
    return TimeWindowResolver.resolve_time_windows(configuration, release_type, vtc_metadata)


def get_time_window_summary(
    configuration: Dict[str, Any],
    release_type: Optional[str] = None,
    vtc_metadata: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Convenience function for getting time window configuration summary.
    
    Args:
        configuration: Pipeline configuration dictionary
        release_type: Release type for conversion context
        vtc_metadata: VTC metadata for additional context
        
    Returns:
        Dict[str, Any]: Configuration summary
    """
    return TimeWindowResolver.get_configuration_summary(configuration, release_type, vtc_metadata)