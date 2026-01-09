"""
Handles all data cleaning and transformation operations
Pure functions with no side effects or external dependencies

Key responsibilities:
- Version string normalization
- Data type conversions
- Field standardization
- Data cleaning operations
"""

import pandas as pd
import numpy as np
from typing import Any, Optional

from src.utils.logger import logger as powertools_logger, log_operation
from ...ata_result_schema import SchemaTransformer

class DataProcessor:
    """Stateless data processing operations"""
    
    def __init__(self, logger: Optional[Any] = None):
        """
        Initialize DataProcessor with injected dependencies.
        
        Args:
            logger: Logger instance for data processing logging
        """
        self.logger = logger or powertools_logger
    @staticmethod
    def clean_all_fields(buffered_data: pd.DataFrame) -> pd.DataFrame:
        """
        Clean the all_fields column - Legacy compatible version.
        Preserves exact version strings for proper filtering (matches legacy ata_logic.py behavior).
        """
        cleaned_data = buffered_data.copy()
        # Legacy compatibility: Keep exact version strings without normalization
        # This allows version filtering to work properly with specific version names
        # like 'CGM4331COM_8.0p4s1_PROD_sey' vs 'CGM4331COM_7.9p15s1_PROD_sey'
        if 'version' in cleaned_data.columns:
            # Only convert to string type, no regex replacement
            cleaned_data["version"] = cleaned_data["version"].astype(str)
        elif 'all_fields' in cleaned_data.columns:
            # Legacy compatibility: convert all_fields to version
            cleaned_data["version"] = cleaned_data["all_fields"].astype(str)
            cleaned_data = cleaned_data.drop(columns=['all_fields'])
        return cleaned_data

    @staticmethod
    def process_count(value: Any) -> Any:
        """
        Round to 4 decimal places or convert to int if whole number
        Replaces: process_count() from production_ata.py
        """
        if value is None:
            return 0
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return round(value, 4)

    @staticmethod
    def normalize_partner_name(partner: str) -> str:
        """Normalize partner names (VTC uses caps, daily_metrics uses lowercase)"""
        if not isinstance(partner, str):
            return ""
        return partner.strip().lower()

    @staticmethod
    def normalize_date_format(date_str: str) -> str:
        """Normalize date strings to YYYY-MM-DD HH:MM:SS format"""
        import pandas as pd
        if not isinstance(date_str, str) or not date_str.strip():
            return ""
        try:
            dt = pd.to_datetime(date_str, errors="coerce")
            if pd.isnull(dt):
                return ""
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return ""

    @staticmethod
    def extract_version_info(attributes: dict) -> str:
        """Extract version from attributes with fallbacks"""
        if not isinstance(attributes, dict):
            return ""
        return attributes.get('imageName') or attributes.get('version') or ""

    def prepare_dataframe_for_analysis(self, df: pd.DataFrame, required_cols=None) -> pd.DataFrame:
        """Prepare DataFrame with proper data types and validation using standardized column names."""
        import pandas as pd
        if df is None or not isinstance(df, pd.DataFrame) or df.empty:
            return pd.DataFrame()
        df = df.copy()
        
        # Detect schema type and handle accordingly
        schema_type = self.detect_dataframe_schema(df)
        
        if schema_type == 'hierarchical':
            # Flatten hierarchical data to standardized format
            self.logger.info("📊 PREPARING HIERARCHICAL DATA: Flattening to standardized format", extra={})
            df = self.flatten_hierarchical_dataframe(df)
        elif schema_type == 'pre_flattened_hierarchical':
            # Data is already in standardized format - no conversion needed
            self.logger.info("📊 PRE-FLATTENED HIERARCHICAL DATA: Already in standardized format", extra={})
            
        # Ensure 'metrics_date' is datetime if present
        if 'metrics_date' in df.columns:
            df['metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        
        # Type conversion utilities: convert numeric columns
        for col in df.select_dtypes(include=['object']).columns:
            if col.endswith('_count') or col.endswith('_reported') or col.endswith('_num'):
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0).astype(int)
        
        # Data quality checks: drop rows with all NaN
        df = df.dropna(how='all')
        
        # Schema preparation: ensure required standardized columns exist
        if required_cols is None:
            required_cols = ['metrics_date', 'partner', 'version', 'metric_path', 'device_reported']
        for col in required_cols:
            if col not in df.columns:
                df[col] = None
                
        return df

    def detect_dataframe_schema(self, df: pd.DataFrame) -> str:
        """
        Detect if DataFrame contains standardized, hierarchical, or pre-flattened hierarchical schema.
        
        Args:
            df: DataFrame to analyze
            
        Returns:
            'standardized', 'hierarchical', or 'pre_flattened_hierarchical' based on schema detection
        """
        if df.empty:
            return 'standardized'
        
        try:
            # Check if we have pre-flattened hierarchical data from SchemaTransformer
            # This data has standardized columns: version, metric_path, device_reported, partner, metrics_date
            if all(col in df.columns for col in ['version', 'metric_path', 'device_reported']):
                self.logger.debug("🔍 DATAFRAME SCHEMA DETECTED: pre_flattened_hierarchical (standardized format)", extra={})
                return 'pre_flattened_hierarchical'
            
            # Check if we have a parameters column with nested data
            if 'parameters' in df.columns:
                # Sample the first non-null parameters entry
                for params in df['parameters']:
                    if params and isinstance(params, dict):
                        # Use SchemaTransformer to detect schema type
                        schema_transformer = SchemaTransformer()
                        schema_type = schema_transformer._detect_schema_type_direct(params)
                        self.logger.debug(f"🔍 DATAFRAME SCHEMA DETECTED: {schema_type}", extra={})
                        return schema_type
                        
            # Check if we have standardized columns
            if all(col in df.columns for col in ['version', 'metric_path', 'device_reported']):
                return 'standardized'
                
            # Default to standardized if uncertain
            return 'standardized'
            
        except Exception as e:
            self.logger.warning(f"Schema detection failed in DataProcessor: {e}. Defaulting to standardized.", extra={})
            return 'standardized'

    def flatten_hierarchical_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Convert hierarchical DataFrame to standardized format.
        
        Args:
            df: DataFrame with hierarchical parameters column
            
        Returns:
            Flattened DataFrame with standardized columns: version, metric_path, device_reported
        """
        if df.empty:
            return df
            
        try:
            # Convert DataFrame to list of dictionaries format expected by SchemaTransformer
            daily_metrics_docs = df.to_dict('records')
            
            # Use SchemaTransformer to flatten the data
            schema_transformer = SchemaTransformer()
            flattened_df = schema_transformer.flatten_hierarchical_data(daily_metrics_docs)
            
            # SchemaTransformer already outputs standardized column names - no conversion needed
            if not flattened_df.empty:
                self.logger.info(f"📊 DATAFRAME FLATTENING: Converted {len(df)} hierarchical records to {len(flattened_df)} standardized records")
                return flattened_df
            else:
                self.logger.warning("Flattening resulted in empty DataFrame, returning original", extra={})
                return df
            
        except Exception as e:
            self.logger.error(f"Failed to flatten hierarchical DataFrame: {e}", extra={})
            return df  # Return original if flattening fails
    
    def _validate_standardized_format(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Validate and ensure DataFrame has standardized column format.
        
        SchemaTransformer already outputs standardized column names, so this method
        just validates the format and ensures required columns exist.
        
        Args:
            df: DataFrame from SchemaTransformer with standardized columns
            
        Returns:
            DataFrame with validated standardized columns: version, metric_path, device_reported
        """
        try:
            if df.empty:
                self.logger.warning("Empty DataFrame provided for standardized format validation", extra={})
                return pd.DataFrame()
            
            # Required standardized columns
            required_columns = ['version', 'metric_path', 'device_reported']
            
            # Check if all required columns exist
            missing_columns = [col for col in required_columns if col not in df.columns]
            if missing_columns:
                self.logger.error(f"Missing required standardized columns: {missing_columns}. Available: {list(df.columns)}")
                return pd.DataFrame()
            
            # Ensure optional columns exist with defaults
            if 'partner' not in df.columns:
                df['partner'] = ''
            if 'device_type' not in df.columns:
                df['device_type'] = ''
            if 'metrics_date' not in df.columns:
                df['metrics_date'] = pd.NaT
            
            # Remove any rows with missing essential data
            essential_cols = ['version', 'metric_path']
            for col in essential_cols:
                df = df[df[col].notna() & (df[col] != '')]
            
            self.logger.info(f"Standardized format validation completed: {len(df)} rows with columns: {list(df.columns)}")
            return df
            
        except Exception as e:
            self.logger.error(f"Failed to validate standardized format: {e}", extra={})
            self.logger.error(f"DataFrame columns: {list(df.columns) if not df.empty else 'empty'}")
            return df
