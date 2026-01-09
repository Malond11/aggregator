"""
Validates data availability and quality
Key features:
- VTC entry validation against daily_metrics
- Data quality checks
- Schema validation
- Missing data detection
"""

class DataValidator:
    """Validates data availability and quality"""
    def __init__(self, connection_manager):
        self.connection_manager = connection_manager

    def validate_vtc_entry_has_data(self, partner, version, compare_date, platform=None, feature=None):
        """
        Validate that a VTC entry has corresponding data in daily_metrics (refactored).
        """
        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import logger, log_operation
        import logging, json
        log_operation(
            "VALIDATION START: DocumentDB exact query approach (refactored)",
            details={"partner": partner, "version": version, "compare_date": compare_date, "platform": platform},
            status="info",
            correlation_id=None
        )
        try:
            client = self.connection_manager.get_client()
            target_db = client["release_hound_2_0"]
            collection = target_db['daily_metrics']
            validation_query = {
                "metrics_date": f"{compare_date} 00:00:00",
                "attributes.partner": partner,
                "attributes.imageName": version
            }
            if platform is not None:
                validation_query["rdk_type"] = platform
            if feature is not None:
                validation_query["feature"] = feature
            if feature is not None:
                logging.info(f"🔧 VALIDATION STRATEGY: Checking for feature-specific data for version/partner/date/feature (WITH feature filter: {feature})")
            else:
                logging.info(f"🔧 VALIDATION STRATEGY: Checking for ANY data for version/partner/date (no feature filter)")
            processed_validation_query = process_date_fields_in_query(validation_query)
            platform_info = f"Platform={platform}" if platform else "Platform=ALL"
            validation_query_info = f"📝 EXACT QUERY STRUCTURE: Database=release_hound_2_0, Collection=daily_metrics, {platform_info}, Operation=count_documents(), Query={json.dumps(processed_validation_query, separators=(',', ':'), default=str)}"
            document_count = collection.count_documents(processed_validation_query)
            if document_count > 0:
                log_operation(
                    "VALIDATION PASSED: Found documents (refactored)",
                    details={"document_count": document_count},
                    status="success",
                    correlation_id=None
                )
                return True
            else:
                log_operation(
                    "VALIDATION FAILED: No documents found for exact query (refactored)",
                    details={},
                    status="warning",
                    correlation_id=None
                )
                return False
        except Exception as e:
            log_operation(
                "VALIDATION ERROR: Exception during validation (refactored)",
                details=str(e),
                status="error",
                correlation_id=None
            )
            return False

    def validate_schema(self, df, required_columns=None, required_types=None):
        """
        Validate that the DataFrame has required columns and types.
        Returns (bool, list of errors)
        """
        import pandas as pd
        errors = []
        if required_columns:
            missing = [col for col in required_columns if col not in df.columns]
            if missing:
                errors.append(f"Missing columns: {missing}")
        if required_types:
            for col, typ in required_types.items():
                if col in df.columns and not pd.api.types.is_dtype_equal(df[col].dtype, typ):
                    errors.append(f"Column {col} has type {df[col].dtype}, expected {typ}")
        return (len(errors) == 0, errors)

    def validate_data_quality(self, df):
        """
        Comprehensive data quality validation.
        Checks for required columns, nulls, types, and basic statistics.
        Returns a dict with quality metrics.
        """
        import pandas as pd
        quality_report = {
            'row_count': len(df),
            'missing_values': df.isnull().sum().to_dict() if hasattr(df, 'isnull') else {},
            'columns': list(df.columns) if hasattr(df, 'columns') else [],
            'quality_passed': True,
            'outliers': {},
            'notes': []
        }
        # Example: check for outliers in numeric columns
        for col in df.select_dtypes(include=['number']).columns:
            series = df[col]
            if len(series) > 0:
                mean = series.mean()
                std = series.std()
                outlier_count = ((series < mean - 3*std) | (series > mean + 3*std)).sum()
                if outlier_count > 0:
                    quality_report['outliers'][col] = int(outlier_count)
                    quality_report['quality_passed'] = False
                    quality_report['notes'].append(f"{outlier_count} outliers in {col}")
        # Example: check for required columns
        required_columns = ['metrics_date', 'partner', 'code']
        missing = [col for col in required_columns if col not in df.columns]
        if missing:
            quality_report['quality_passed'] = False
            quality_report['notes'].append(f"Missing columns: {missing}")
        return quality_report
