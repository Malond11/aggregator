"""
VTC to Daily Metrics Matching Debug Module

This module analyzes VTC entries against bulk daily metrics data to identify
matching patterns and mismatches. Helps diagnose why certain VTCs produce
empty results and identifies systematic data gaps.

All output is prefixed with [DEBUG] for easy filtering in CloudWatch.
"""

import os
from typing import Dict, List, Any, Optional, Tuple
from collections import defaultdict
from datetime import datetime
import logging
import pandas as pd


class VTCMatchAnalyzer:
    """Analyzes VTC to daily metrics matching patterns for debugging."""
    
    def __init__(self, logger: Optional[logging.Logger] = None):
        """
        Initialize the analyzer.
        
        Args:
            logger: Logger instance for output
        """
        self.logger = logger or logging.getLogger(__name__)
        
    def analyze_vtc_matches(self, 
                           vtc_entries: List[Dict[str, Any]], 
                           bulk_daily_metrics: List[Dict[str, Any]],
                           feature: str = 'web_config') -> Dict[str, Any]:
        """
        Analyze VTC entries against bulk daily metrics to find matches and mismatches.
        
        Args:
            vtc_entries: List of VTC entries to analyze
            bulk_daily_metrics: Bulk fetched daily metrics data
            feature: Feature name for filtering
            
        Returns:
            Dictionary with analysis statistics
        """
        # Check if VTC entries are provided and valid
        if not vtc_entries:
            self._log_debug("No VTC entries to analyze")
            return {}
        
        # Check if bulk_daily_metrics has data based on its type
        has_metrics = False
        if bulk_daily_metrics is not None:
            if isinstance(bulk_daily_metrics, pd.DataFrame):
                has_metrics = not bulk_daily_metrics.empty
            elif isinstance(bulk_daily_metrics, list):
                has_metrics = len(bulk_daily_metrics) > 0
        
        if not has_metrics:
            self._log_debug("No daily metrics to analyze")
            return {}
            
        # Build index of available data
        metrics_index = self._build_metrics_index(bulk_daily_metrics)
        
        # Analyze each VTC
        analysis_results = {
            'total_vtcs': len(vtc_entries),
            'fully_matched': 0,
            'partial_matched': 0,
            'no_match': 0,
            'match_details': [],
            'missing_patterns': defaultdict(int),
            'xconf_group_distribution': defaultdict(int),
            'partner_distribution': defaultdict(int)
        }
        
        for vtc in vtc_entries:
            match_result = self._analyze_single_vtc(vtc, metrics_index, feature)
            analysis_results['match_details'].append(match_result)
            
            # Update statistics
            if match_result['base_matched'] and match_result['compare_matched']:
                analysis_results['fully_matched'] += 1
            elif match_result['base_matched'] or match_result['compare_matched']:
                analysis_results['partial_matched'] += 1
            else:
                analysis_results['no_match'] += 1
                
            # Track missing patterns
            if not match_result['base_matched']:
                pattern = self._get_missing_pattern(vtc, 'base')
                analysis_results['missing_patterns'][pattern] += 1
            if not match_result['compare_matched']:
                pattern = self._get_missing_pattern(vtc, 'compare')
                analysis_results['missing_patterns'][pattern] += 1
        
        # Generate and log the report
        self._log_summary_report(analysis_results)
        
        return analysis_results
    
    def _build_metrics_index(self, bulk_daily_metrics: List[Dict[str, Any]]) -> Dict[str, set]:
        """
        Build an index of available version/partner/xconf_group combinations.
        
        Args:
            bulk_daily_metrics: Raw daily metrics documents
            
        Returns:
            Dictionary with indexed data for fast lookup
        """
        index = {
            'combinations': set(),  # (version, partner, xconf_group) tuples
            'xconf_groups': defaultdict(int),
            'partners': defaultdict(int),
            'versions': defaultdict(int)
        }
        
        for doc in bulk_daily_metrics:
            version = doc.get('attributes', {}).get('imageName', '')
            partner = doc.get('attributes', {}).get('partner', '').lower()
            xconf_group = doc.get('xconf_group', '').lower()
            
            if version and partner:
                # Add to combinations
                index['combinations'].add((version, partner, xconf_group))
                
                # Track distributions
                index['xconf_groups'][xconf_group] += 1
                index['partners'][partner] += 1
                index['versions'][version] += 1
        
        return index
    
    def _analyze_single_vtc(self, vtc: Dict[str, Any], 
                           metrics_index: Dict[str, set],
                           feature: str) -> Dict[str, Any]:
        """
        Analyze a single VTC entry against the metrics index.
        
        Args:
            vtc: VTC entry to analyze
            metrics_index: Indexed daily metrics data
            feature: Feature name
            
        Returns:
            Match analysis for this VTC
        """
        result = {
            'run_id': vtc.get('run_id', 'unknown'),
            'base_version': vtc.get('base_version', ''),
            'compare_version': vtc.get('compare_version', ''),
            'partner': vtc.get('partner', '').lower(),
            'base_penetration': vtc.get('base_penetration', ''),
            'current_penetration': vtc.get('current_penetration', ''),
            'base_matched': False,
            'compare_matched': False,
            'base_match_count': 0,
            'compare_match_count': 0
        }
        
        # Normalize penetrations to xconf_groups
        base_xconf = self._normalize_penetration(result['base_penetration'])
        compare_xconf = self._normalize_penetration(result['current_penetration'])
        
        result['base_xconf_group'] = base_xconf
        result['compare_xconf_group'] = compare_xconf
        
        # Check for base version match
        if self._check_combination_exists(result['base_version'], 
                                         result['partner'], 
                                         base_xconf, 
                                         metrics_index):
            result['base_matched'] = True
            result['base_match_count'] = self._count_matches(
                result['base_version'], 
                result['partner'], 
                base_xconf, 
                metrics_index
            )
        
        # Check for compare version match
        if self._check_combination_exists(result['compare_version'],
                                         result['partner'],
                                         compare_xconf,
                                         metrics_index):
            result['compare_matched'] = True
            result['compare_match_count'] = self._count_matches(
                result['compare_version'],
                result['partner'],
                compare_xconf,
                metrics_index
            )
        
        return result
    
    def _normalize_penetration(self, penetration: str) -> str:
        """
        Normalize penetration value to xconf_group.
        
        Args:
            penetration: Raw penetration value
            
        Returns:
            Normalized xconf_group name
        """
        # Simple normalization mapping
        penetration_map = {
            'LKG': 'general_population',
            'PI30': 'pi30',
            'I1': 'i1',
            'I2': 'i2',
            'PP1': 'pp1',
            'PP2': 'pp2'
        }
        
        # Handle combined penetrations
        if '_' in penetration:
            # For combined like "I1_PP1", just use the first one for now
            first_part = penetration.split('_')[0]
            return penetration_map.get(first_part, penetration.lower())
        
        return penetration_map.get(penetration, penetration.lower())
    
    def _check_combination_exists(self, version: str, partner: str, 
                                  xconf_group: str, metrics_index: Dict) -> bool:
        """Check if a version/partner/xconf_group combination exists in the data."""
        return (version, partner, xconf_group) in metrics_index['combinations']
    
    def _count_matches(self, version: str, partner: str,
                      xconf_group: str, metrics_index: Dict) -> int:
        """Count how many documents match the combination."""
        # For now, return 1 if exists, 0 if not
        # Could be enhanced to count actual documents
        return 1 if self._check_combination_exists(version, partner, xconf_group, metrics_index) else 0
    
    def _get_missing_pattern(self, vtc: Dict[str, Any], version_type: str) -> str:
        """
        Generate a pattern string for a missing match.
        
        Args:
            vtc: VTC entry
            version_type: 'base' or 'compare'
            
        Returns:
            Pattern string describing the missing combination
        """
        if version_type == 'base':
            xconf = self._normalize_penetration(vtc.get('base_penetration', ''))
            version = vtc.get('base_version', 'unknown')
        else:
            xconf = self._normalize_penetration(vtc.get('current_penetration', ''))
            version = vtc.get('compare_version', 'unknown')
        
        partner = vtc.get('partner', 'unknown')
        
        # Create pattern string
        return f"partner={partner}, xconf_group={xconf}"
    
    def _log_summary_report(self, analysis: Dict[str, Any]) -> None:
        """
        Log a formatted summary report of the analysis.
        
        Args:
            analysis: Analysis results dictionary
        """
        total = analysis['total_vtcs']
        fully_matched = analysis['fully_matched']
        partial = analysis['partial_matched']
        no_match = analysis['no_match']
        
        # Calculate percentages
        fully_pct = (fully_matched / total * 100) if total > 0 else 0
        partial_pct = (partial / total * 100) if total > 0 else 0
        no_match_pct = (no_match / total * 100) if total > 0 else 0
        
        # Log header
        self._log_debug("=" * 80)
        self._log_debug("VTC → DAILY METRICS MATCHING ANALYSIS")
        self._log_debug("=" * 80)
        
        # Log summary
        self._log_debug(f"Summary: {total} VTCs | "
                       f"{fully_matched} fully matched ({fully_pct:.1f}%) | "
                       f"{partial} partial ({partial_pct:.1f}%) | "
                       f"{no_match} no match ({no_match_pct:.1f}%)")
        
        # Log top missing patterns
        if analysis['missing_patterns']:
            self._log_debug("")
            self._log_debug("TOP MISSING PATTERNS:")
            
            sorted_patterns = sorted(analysis['missing_patterns'].items(), 
                                   key=lambda x: x[1], reverse=True)
            
            for i, (pattern, count) in enumerate(sorted_patterns[:5], 1):
                self._log_debug(f"{i}. [{count} VTCs] {pattern} → NO DATA")
        
        # Log sample mismatches
        mismatches = [d for d in analysis['match_details'] 
                     if not (d['base_matched'] and d['compare_matched'])]
        
        if mismatches:
            self._log_debug("")
            self._log_debug("SAMPLE MISMATCHES (first 5):")
            self._log_debug("-" * 80)
            
            for i, mismatch in enumerate(mismatches[:5], 1):
                self._log_debug(f"VTC #{i}: {mismatch['run_id']}")
                
                # Base version info
                base_status = "✅ MATCHED" if mismatch['base_matched'] else "❌ NO MATCH"
                base_count = f"({mismatch['base_match_count']} docs)" if mismatch['base_matched'] else "(0 docs)"
                self._log_debug(f"  BASE: {mismatch['base_version'][:30]} | "
                              f"{mismatch['base_xconf_group']} | "
                              f"{mismatch['partner']} → {base_status} {base_count}")
                
                # Compare version info
                compare_status = "✅ MATCHED" if mismatch['compare_matched'] else "❌ NO MATCH"
                compare_count = f"({mismatch['compare_match_count']} docs)" if mismatch['compare_matched'] else "(0 docs)"
                self._log_debug(f"  COMPARE: {mismatch['compare_version'][:30]} | "
                              f"{mismatch['compare_xconf_group']} | "
                              f"{mismatch['partner']} → {compare_status} {compare_count}")
                
                if i < len(mismatches[:5]):
                    self._log_debug("")
        
        self._log_debug("=" * 80)
    
    def _log_debug(self, message: str) -> None:
        """
        Log a message with [DEBUG] prefix.
        
        Args:
            message: Message to log
        """
        self.logger.info(f"[DEBUG] {message}")