"""
Impact Score Calculator for All Issues Error Compare Feature
This module integrates with the rdk_data_science-scoring-test layer to calculate
impact scores based on moving averages and comparison metrics.
"""

import logging
import pandas as pd
import numpy as np
from typing import Dict, List, Any, Optional
from src.utils.logger import logger as powertools_logger

# Try to import from the rdk_data_science-scoring-test layer
try:
    from rdk_data_science.scoring import calculate_rh_impact_scores
    SCORING_LAYER_AVAILABLE = True
except ImportError:
    SCORING_LAYER_AVAILABLE = False
    calculate_rh_impact_scores = None


class ImpactScoreCalculator:
    """
    Calculator for impact scores using the RDK Data Science scoring layer.
    This class processes ATA results for all_issues_error_compare feature
    and enriches them with impact scores.
    """
    
    def __init__(self, logger: Optional[logging.Logger] = None):
        """
        Initialize the Impact Score Calculator.
        
        Args:
            logger: Logger instance for debugging and error tracking
        """
        self.logger = logger or powertools_logger
        
        if not SCORING_LAYER_AVAILABLE:
            self.logger.warning(
                "RDK Data Science scoring layer not available. "
                "Impact scores will default to 0.0"
            , extra={})
    
    def calculate_impact_scores(self, ata_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Calculate impact scores for all_issues_error_compare results.
        
        Args:
            ata_results: List of ATA result dictionaries with parameters containing markers
            
        Returns:
            List of ATA results with impact_score added to each marker's metrics
        """
        # Check if scoring layer is available
        if not SCORING_LAYER_AVAILABLE:
            self.logger.debug("Scoring layer not available, setting impact_score to 0.0 for all markers", extra={})
            return self._add_default_impact_scores(ata_results)
        
        try:
            # Extract marker data for impact score calculation
            marker_data = self._extract_marker_data(ata_results)
            
            if not marker_data:
                self.logger.info("No valid marker data found for impact score calculation", extra={})
                return self._add_default_impact_scores(ata_results)
            
            # Convert to DataFrame for scoring calculation
            df = pd.DataFrame(marker_data)
            
            # Ensure required columns exist
            if 'moving_average' not in df.columns or 'compare_metrics' not in df.columns:
                self.logger.warning(
                    f"Missing required columns for impact score calculation. "
                    f"Available columns: {df.columns.tolist()}"
                )
                return self._add_default_impact_scores(ata_results)
            
            # Normalize numeric columns and enforce valid range expected by scoring layer
            df = df.copy()
            for column in ('moving_average', 'compare_metrics'):
                df[column] = pd.to_numeric(df[column], errors='coerce')

            # Identify markers with invalid data (NaN or percentages outside 0-100 range)
            required_columns = ['moving_average', 'compare_metrics']
            valid_mask = df[required_columns].notna().all(axis=1)
            valid_mask &= df['moving_average'].between(0, 100)
            valid_mask &= df['compare_metrics'].between(0, 100)

            valid_df = df[valid_mask]
            invalid_df = df[~valid_mask]

            if not invalid_df.empty:
                invalid_samples = (
                    invalid_df[['result_id', 'marker', 'moving_average', 'compare_metrics']]
                    .head(5)
                    .to_dict('records')
                )
                self.logger.warning(
                    "Skipping %d markers with out-of-range or invalid percentage values before impact scoring. Samples: %s",
                    len(invalid_df),
                    invalid_samples
                )

            if valid_df.empty:
                self.logger.warning(
                    "No valid markers remain after filtering; defaulting impact scores to 0.0"
                , extra={})
                return self._add_default_impact_scores(ata_results)

            # Calculate impact scores using the layer function
            self.logger.info(f"Calculating impact scores for {len(valid_df)} markers")
            
            # Log sample of input data for debugging
            if len(valid_df) > 0:
                self.logger.debug(
                    f"Sample input markers: {valid_df['marker'].head().tolist()}"
                )
            
            df_with_scores = calculate_rh_impact_scores(valid_df)

            if not invalid_df.empty:
                invalid_df = invalid_df.assign(impact_score=0.0)
                # Align columns before concatenation
                invalid_df = invalid_df.reindex(columns=df_with_scores.columns, fill_value=np.nan)
                df_with_scores = pd.concat([df_with_scores, invalid_df], ignore_index=True)
            
            # Log results for debugging
            if 'impact_score' in df_with_scores.columns:
                score_summary = df_with_scores['impact_score'].describe()
                self.logger.info(f"Impact score summary - Count: {len(df_with_scores)}, "
                                f"Non-NaN: {df_with_scores['impact_score'].notna().sum()}, "
                                f"NaN: {df_with_scores['impact_score'].isna().sum()}")
                
                # Log a few examples
                for _, row in df_with_scores.head(3).iterrows():
                    self.logger.debug(f"Marker: {row.get('marker', 'unknown')}, "
                                    f"Impact Score: {row.get('impact_score', 'N/A')}")
            
            # Map impact scores back to results
            return self._map_impact_scores_to_results(ata_results, df_with_scores)
            
        except Exception as e:
            self.logger.error(f"Error calculating impact scores: {str(e)}")
            return self._add_default_impact_scores(ata_results)
    
    def _extract_marker_data(self, ata_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Extract marker-level data from ATA results for impact score calculation.
        
        Args:
            ata_results: List of ATA result dictionaries
            
        Returns:
            List of marker data dictionaries with required fields
        """
        marker_data = []
        skipped_count = 0
        total_markers = 0
        
        for result in ata_results:
            parameters = result.get('parameters', {})
            result_id = result.get('run_id', 'unknown')
            
            for marker_name, marker_info in parameters.items():
                total_markers += 1
                metrics = marker_info.get('metrics', {})
                
                # Extract required fields
                moving_avg = metrics.get('moving_average', 0.0)
                compare_pct = metrics.get('compare_percentage', 0.0)
                
                # Skip markers with zero values for BOTH metrics (no data to score)
                # This is different from device count filtering - these markers have
                # already passed device count validation but have no percentage data
                if moving_avg == 0 and compare_pct == 0:
                    skipped_count += 1
                    continue
                
                marker_record = {
                    'result_id': result_id,
                    'marker': marker_name,
                    'moving_average': moving_avg,  # Layer expects percentage (0-100), normalizes internally
                    'compare_metrics': compare_pct,  # Layer expects percentage (0-100), normalizes internally
                    # Include additional fields that might be useful for scoring
                    'base_percentage': metrics.get('base_percentage', 0.0),  # Keep as percentage (0-100)
                    'difference': metrics.get('difference', 0.0),  # Keep as percentage (0-100)
                    'decision': metrics.get('decision', 'Go')
                }
                
                marker_data.append(marker_record)
        
        # Log summary instead of individual markers
        if skipped_count > 0:
            self.logger.info(
                f"Impact score calculation summary: {len(marker_data)} markers scored, "
                f"{skipped_count} markers skipped (no percentage data available)",
                extra={
                    "total_markers": total_markers,
                    "scored_markers": len(marker_data),
                    "skipped_markers": skipped_count,
                    "skip_reason": "zero_percentages"
                }
            )
        else:
            self.logger.debug(f"Extracted {len(marker_data)} markers for impact score calculation")
        
        return marker_data
    
    def _map_impact_scores_to_results(
        self, 
        ata_results: List[Dict[str, Any]], 
        df_with_scores: pd.DataFrame
    ) -> List[Dict[str, Any]]:
        """
        Map calculated impact scores back to the original ATA results structure.
        
        Args:
            ata_results: Original ATA results
            df_with_scores: DataFrame with calculated impact scores
            
        Returns:
            ATA results with impact_score added to each marker's metrics
        """
        # Create lookup dictionary for impact scores
        score_lookup = {}
        if 'result_id' in df_with_scores.columns and 'marker' in df_with_scores.columns:
            for _, row in df_with_scores.iterrows():
                key = (row['result_id'], row['marker'])
                score_lookup[key] = row.get('impact_score', 0.0)
        
        # Add impact scores to results
        for result in ata_results:
            result_id = result.get('run_id', 'unknown')
            parameters = result.get('parameters', {})
            
            for marker_name, marker_info in parameters.items():
                metrics = marker_info.get('metrics', {})
                
                # Look up impact score
                key = (result_id, marker_name)
                impact_score = score_lookup.get(key, 0.0)
                
                # Add impact score to metrics
                metrics['impact_score'] = float(impact_score)
        
        return ata_results
    
    def _add_default_impact_scores(self, ata_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Add default impact_score of 0.0 to all markers in the results.
        
        Args:
            ata_results: List of ATA result dictionaries
            
        Returns:
            ATA results with impact_score=0.0 added to each marker's metrics
        """
        for result in ata_results:
            parameters = result.get('parameters', {})
            
            for marker_name, marker_info in parameters.items():
                metrics = marker_info.get('metrics', {})
                
                # Add default impact score
                metrics['impact_score'] = 0.0
        
        return ata_results
    
    def process_single_result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process a single ATA result to add impact scores.
        
        Args:
            result: Single ATA result dictionary
            
        Returns:
            Result with impact_score added to each marker's metrics
        """
        return self.calculate_impact_scores([result])[0]