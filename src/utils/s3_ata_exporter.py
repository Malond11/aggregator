"""
S3 ATA Results Exporter
Exports ATA analysis results to S3 bucket for archival and external access
"""

import json
import boto3
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional
from botocore.exceptions import ClientError, NoCredentialsError

class S3ATAExporter:
    """
    S3 exporter for ATA analysis results
    Handles uploading ATA results to S3 bucket with timestamped filenames
    
    S3 Export is OPTIONAL - if environment variables are not configured, 
    export operations will be silently skipped.
    
    Environment Variables:
        S3_ATA_BUCKET: S3 bucket name for ATA results (REQUIRED for S3 export)
        S3_ATA_PREFIX: Base prefix for S3 keys (optional, defaults to empty prefix)
        S3_EXPORT_CSV_ENABLED: Enable/disable CSV export (optional, defaults to "false")
        
    Behavior:
        - If S3_ATA_BUCKET is not set: S3 export is disabled, operations return "skipped" status
        - If S3_ATA_BUCKET is set but S3_ATA_PREFIX is not: Uses empty prefix (root of bucket)
        - CSV export is DISABLED by default; set S3_EXPORT_CSV_ENABLED=true to enable
        - All export operations gracefully handle disabled state without errors
    """
    
    def __init__(self, bucket_name: str = None, base_prefix: str = None):
        """
        Initialize S3 ATA Exporter
        
        Args:
            bucket_name: S3 bucket name (if None, reads from S3_ATA_BUCKET env var)
            base_prefix: Base prefix for S3 keys (if None, reads from S3_ATA_PREFIX env var)
        """
        # Read from environment variables with NO defaults - if not set, S3 export will be skipped
        # Strip whitespace to prevent validation errors from trailing/leading spaces
        self.bucket_name = bucket_name or (os.getenv('S3_ATA_BUCKET', '').strip() or None)
        self.base_prefix = base_prefix or (os.getenv('S3_ATA_PREFIX', '').strip() or None)
        
        # If bucket_name is not provided and not in env vars, S3 export is disabled
        self.s3_export_enabled = bool(self.bucket_name)
        
        # CSV export control - disabled by default
        self.csv_export_enabled = os.getenv('S3_EXPORT_CSV_ENABLED', 'false').lower() == 'true'
        
        if not self.s3_export_enabled:
            self.bucket_name = None
            self.base_prefix = None
        else:
            # Ensure trailing slash for prefix if provided
            if self.base_prefix:
                self.base_prefix = self.base_prefix.rstrip('/') + '/'
            else:
                self.base_prefix = ''  # Empty prefix if not specified
        
        self.s3_client = None
        self.service_name = "s3_ata_exporter"
        
        # Configure logging
        self.logger = logging.getLogger(self.service_name)
        if not self.logger.handlers:
            handler = logging.StreamHandler()
            formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
            handler.setFormatter(formatter)
            self.logger.addHandler(handler)
            self.logger.setLevel(logging.DEBUG)
        
        # Log configuration source
        if self.s3_export_enabled:
            bucket_source = "parameter" if bucket_name else "S3_ATA_BUCKET env var"
            prefix_source = "parameter" if base_prefix else "S3_ATA_PREFIX env var" if os.getenv('S3_ATA_PREFIX') else "not specified"
            
            self.logger.info(f"S3 ATA Exporter Configuration: bucket='{self.bucket_name}', prefix='{self.base_prefix}', csv_enabled={self.csv_export_enabled}")
        else:
            self.logger.info(f"S3 ATA Export: DISABLED (S3_ATA_BUCKET environment variable not set)")
    
    def _get_s3_client(self):
        """Get or create S3 client with error handling"""
        if self.s3_client is None:
            try:
                self.s3_client = boto3.client('s3')
                self.logger.info(f"S3 client initialized successfully")
            except NoCredentialsError:
                self.logger.error("❌ AWS credentials not found. Please configure AWS credentials.")
                raise
            except Exception as e:
                self.logger.error(f"❌ Failed to initialize S3 client: {e}")
                raise
        return self.s3_client
    
    def generate_filename(self, analysis_metadata: Dict = None) -> str:
        """
        Generate timestamped filename for ATA results
        
        Args:
            analysis_metadata: Optional metadata to include in filename
            
        Returns:
            Filename with timestamp and metadata
        """
        # Base timestamp
        timestamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S_%f')[:-3]  # Include milliseconds
        
        # Extract metadata for filename
        filename_parts = [f"ata_results_{timestamp}"]
        
        if analysis_metadata:
            # Add partner if available
            partner = analysis_metadata.get('partner', '').replace(' ', '_').lower()
            if partner:
                filename_parts.append(f"partner_{partner}")
            
            # Add platform if available
            platform = analysis_metadata.get('platform', '').replace(' ', '_').lower()
            if platform:
                filename_parts.append(f"platform_{platform}")
            
            # Add compare_date if available
            compare_date = analysis_metadata.get('compare_date', '')
            if compare_date:
                # Handle both string and datetime formats
                if isinstance(compare_date, datetime):
                    date_str = compare_date.strftime('%Y%m%d')
                else:
                    # Try to parse string date and format consistently
                    try:
                        date_obj = datetime.fromisoformat(str(compare_date).replace('T', ' ').replace('Z', ''))
                        date_str = date_obj.strftime('%Y%m%d')
                    except:
                        date_str = str(compare_date).replace('-', '').replace(' ', '_').replace(':', '')
                filename_parts.append(f"date_{date_str}")
            
            # Add schema format if available
            schema_format = analysis_metadata.get('schema_format', '')
            if schema_format:
                filename_parts.append(f"format_{schema_format}")
        
        filename = "_".join(filename_parts) + ".json"
        self.logger.info(f"Generated filename: {filename}")
        return filename
    
    def _generate_s3_key(self, filename: str, analysis_metadata: Dict = None) -> str:
        """
        Generates the full S3 key including dynamic subfolders based on feature and date.
        Format: base_prefix/feature/MM-DD-YYYY/filename.json
        """
        feature_folder = "unknown_feature"
        date_folder = "unknown_date"

        if analysis_metadata:
            # Extract feature
            feature = analysis_metadata.get('feature', '').replace(' ', '_').lower()
            if feature:
                feature_folder = feature

            # Extract and format compare_date to MM-DD-YYYY
            compare_date = analysis_metadata.get('compare_date', '')
            if compare_date:
                try:
                    if isinstance(compare_date, datetime):
                        date_obj = compare_date
                    else:
                        # Try to parse string date
                        date_obj = datetime.fromisoformat(str(compare_date).replace('T', ' ').replace('Z', ''))
                    date_folder = date_obj.strftime('%m-%d-%Y')
                except Exception:
                    # Fallback if date parsing fails
                    self.logger.warning(f"Could not parse compare_date '{compare_date}'. Using 'unknown_date'.")
                    date_folder = "unknown_date"

        dynamic_path = f"{feature_folder}/{date_folder}/"
        full_s3_key = self.base_prefix + dynamic_path + filename
        self.logger.info(f"Generated S3 key: {full_s3_key}")
        return full_s3_key

    def _sanitize_results(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return shallow copies of result documents without coordinator metadata."""
        sanitized: List[Dict[str, Any]] = []
        for doc in results:
            if not isinstance(doc, dict):
                continue
            cleaned = dict(doc)
            cleaned.pop("metadata", None)
            sanitized.append(cleaned)
        return sanitized

    def export_ata_results_to_s3(self, results: List[Dict], analysis_metadata: Dict = None) -> Dict[str, Any]:
        """
        Export ATA analysis results to S3 bucket
        
        Args:
            results: List of ATA analysis results
            analysis_metadata: Metadata about the analysis (partner, platform, date, etc.)
            
        Returns:
            Dict with export status and S3 details
        """
        # Check if S3 export is enabled
        if not self.s3_export_enabled:
            self.logger.info("S3 EXPORT SKIPPED: S3_ATA_BUCKET environment variable not configured")
            return {
                "status": "skipped",
                "reason": "S3_ATA_BUCKET environment variable not configured",
                "s3_uri": None,
                "file_size": 0
            }
        
        self.logger.info(f"S3 EXPORT START: Exporting {len(results)} results to {self.bucket_name}/{self.base_prefix}")
        
        if not results:
            self.logger.warning("⚠️ No results provided for S3 export")
            return {
                "status": "skipped",
                "reason": "No results to export",
                "s3_uri": None,
                "file_size": 0
            }
        
        try:
            # Get S3 client
            s3_client = self._get_s3_client()
            
            # Generate filename
            filename = self.generate_filename(analysis_metadata)
            # Generate full S3 key with dynamic path
            s3_key = self._generate_s3_key(filename, analysis_metadata)
            
            # Prepare export data with metadata wrapper
            sanitized_results = self._sanitize_results(results)

            # Generate timestamps in UTC and EST
            utc_now = datetime.now(timezone.utc)
            est_now = utc_now - timedelta(hours=5)  # EST is UTC-5

            export_data = {
                "ata_results": sanitized_results,
                "metadata": {
                    "total_results": len(sanitized_results),
                    "export_timestamp_utc": utc_now.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z',
                    "export_timestamp_est": est_now.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + '-05:00',
                    "environment": os.getenv('ENVIRONMENT', 'development'),
                    "export_version": "1.0"
                }
            }
            
            # Convert to JSON
            json_content = json.dumps(export_data, indent=2, default=str, ensure_ascii=False)
            json_bytes = json_content.encode('utf-8')
            file_size = len(json_bytes)
            
            self.logger.info(f"Export data prepared: {s3_key}")
            
            # Upload to S3
            s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=json_bytes,
                ContentType='application/json',
                Metadata={
                    'export-timestamp': datetime.utcnow().isoformat(),
                    'total-results': str(len(sanitized_results)),
                    'analysis-type': analysis_metadata.get('analysis_type', 'ata_analysis') if analysis_metadata else 'ata_analysis',
                    'schema-format': analysis_metadata.get('schema_format', 'unknown') if analysis_metadata else 'unknown'
                }
            )
            
            # Construct S3 URI
            s3_uri = f"s3://{self.bucket_name}/{s3_key}"
            
            self.logger.info(f"S3 EXPORT SUCCESS: {len(results)} results exported to {s3_uri}")
            
            return {
                "status": "success",
                "s3_uri": s3_uri,
                "bucket": self.bucket_name,
                "key": s3_key,
                "filename": filename,
                "file_size": file_size,
                "total_results": len(sanitized_results),
                "export_timestamp": datetime.utcnow().isoformat() + "Z"
            }
            
        except ClientError as e:
            error_code = e.response['Error']['Code']
            error_message = e.response['Error']['Message']
            self.logger.error(f"❌ S3 CLIENT ERROR: {error_code} - {error_message}")
            
            if error_code == 'NoSuchBucket':
                self.logger.error(f"❌ Bucket '{self.bucket_name}' does not exist")
            elif error_code == 'AccessDenied':
                self.logger.error(f"❌ Access denied to bucket '{self.bucket_name}' or key '{s3_key}'")
            
            return {
                "status": "error",
                "error_type": "s3_client_error",
                "error_code": error_code,
                "error_message": error_message,
                "s3_uri": None
            }
            
        except NoCredentialsError:
            self.logger.error("❌ AWS credentials not configured")
            return {
                "status": "error",
                "error_type": "credentials_error",
                "error_message": "AWS credentials not found or invalid",
                "s3_uri": None
            }
            
        except Exception as e:
            self.logger.error(f"❌ UNEXPECTED ERROR during S3 export: {e}")
            import traceback
            self.logger.error(f"📋 Full traceback: {traceback.format_exc()}")
            
            return {
                "status": "error",
                "error_type": "unexpected_error",
                "error_message": str(e),
                "s3_uri": None
            }

    def upload_csv_content(
        self,
        csv_content: str,
        s3_key: str,
        metadata: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Upload a CSV companion file to S3 using the same exporter configuration.
        
        CSV export is DISABLED by default. Enable with S3_EXPORT_CSV_ENABLED=true
        
        Args:
            csv_content: CSV content as string
            s3_key: S3 object key for the CSV file
            metadata: Optional metadata to attach to S3 object
            
        Returns:
            Dict with status, s3_uri, and optional error message
        """
        # Check if CSV export is enabled
        if not self.csv_export_enabled:
            self.logger.info(
                "CSV EXPORT SKIPPED: CSV export disabled (set S3_EXPORT_CSV_ENABLED=true to enable)"
            )
            return {
                "status": "skipped",
                "reason": "CSV export disabled by configuration",
                "s3_uri": None,
            }
        
        # Check if S3 export is enabled
        if not self.s3_export_enabled:
            self.logger.info(
                "CSV EXPORT SKIPPED: S3_ATA_BUCKET environment variable not configured"
            )
            return {
                "status": "skipped",
                "reason": "S3 export disabled",
                "s3_uri": None,
            }

        try:
            s3_client = self._get_s3_client()
            csv_bytes = csv_content.encode("utf-8")

            s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=csv_bytes,
                ContentType="text/csv",
                Metadata=metadata or {},
            )

            s3_uri = f"s3://{self.bucket_name}/{s3_key}"
            self.logger.info(f"CSV EXPORT SUCCESS: Uploaded companion file to {s3_uri}")

            return {
                "status": "success",
                "s3_uri": s3_uri,
                "bucket": self.bucket_name,
                "key": s3_key,
                "file_size": len(csv_bytes),
            }

        except ClientError as e:
            error_code = e.response['Error']['Code']
            error_message = e.response['Error']['Message']
            self.logger.error(f"❌ CSV S3 CLIENT ERROR: {error_code} - {error_message}")
            return {
                "status": "error",
                "error_type": "s3_client_error",
                "error_code": error_code,
                "error_message": error_message,
                "s3_uri": None,
            }
        except Exception as e:  # pylint: disable=broad-except
            self.logger.error(f"❌ CSV EXPORT ERROR: {e}")
            return {
                "status": "error",
                "error_type": "unexpected_error",
                "error_message": str(e),
                "s3_uri": None,
            }
    
    def export_vtc_ata_results(self, ata_analysis_response: Dict) -> Dict[str, Any]:
        """
        Export VTC ATA analysis results to S3
        Convenience method that extracts results and metadata from ATA analysis response
        
        Args:
            ata_analysis_response: Response from run_production_ata_analysis()
            
        Returns:
            Dict with export status and S3 details
        """
        self.logger.info(f"🎯 VTC ATA S3 EXPORT: Processing ATA analysis response for S3 export")
        
        # Extract results from ATA analysis response
        results = ata_analysis_response.get('results', [])
        
        if not results:
            self.logger.warning("⚠️ No results found in ATA analysis response")
            return {
                "status": "skipped",
                "reason": "No results in ATA analysis response",
                "s3_uri": None
            }
        
        # Extract metadata from first result (all results should have similar metadata)
        first_result = results[0] if results else {}
        analysis_metadata = {
            "analysis_type": ata_analysis_response.get('analysis_type', 'production_ata'),
            "schema_format": ata_analysis_response.get('schema_format', 'unknown'),
            "total_results": ata_analysis_response.get('total_results', len(results)),
            "partner": first_result.get('partner', ''),
            "platform": first_result.get('platform', ''),
            "compare_date": first_result.get('compare_date', ''),
            "stored_in_db": ata_analysis_response.get('stored_in_db', False),
            "stored_ids_count": len(ata_analysis_response.get('stored_ids', []))
        }
        # Add 'feature' to analysis_metadata if available in the response
        # This is crucial for creating feature-specific subfolders in S3
        if 'feature' in ata_analysis_response:
            analysis_metadata['feature'] = ata_analysis_response['feature']
        elif 'analysis_type' in analysis_metadata: # Fallback to analysis_type if 'feature' is not directly present
            analysis_metadata['feature'] = analysis_metadata['analysis_type']
        
        self.logger.info(f"📋 Extracted metadata for S3 export:")
        self.logger.info(f"Analysis type: {analysis_metadata['analysis_type']}, Schema format: {analysis_metadata['schema_format']}")
        self.logger.info(f"  👥 Partner: {analysis_metadata['partner']}")
        self.logger.info(f"  🏢 Platform: {analysis_metadata['platform']}")
        self.logger.info(f"  📅 Compare date: {analysis_metadata['compare_date']}")
        
        # Export to S3
        return self.export_ata_results_to_s3(results, analysis_metadata)
    
    def list_exported_files(self, prefix_filter: str = None, max_files: int = 100) -> List[Dict]:
        """
        List previously exported ATA result files in S3
        
        Args:
            prefix_filter: Additional prefix filter (e.g., "partner_videotron")
            max_files: Maximum number of files to return
            
        Returns:
            List of file information dictionaries (empty list if S3 export disabled)
        """
        # Check if S3 export is enabled
        if not self.s3_export_enabled:
            self.logger.info("S3 FILE LISTING SKIPPED: S3_ATA_BUCKET environment variable not configured")
            return []
        
        self.logger.info(f"📋 LISTING S3 FILES: Searching for exported ATA results")
        
        try:
            s3_client = self._get_s3_client()
            
            # Build prefix
            search_prefix = self.base_prefix
            if prefix_filter:
                search_prefix += prefix_filter
            
            self.logger.info(f"  🔍 Search prefix: {search_prefix}")
            
            # List objects
            response = s3_client.list_objects_v2(
                Bucket=self.bucket_name,
                Prefix=search_prefix,
                MaxKeys=max_files
            )
            
            files = []
            if 'Contents' in response:
                for obj in response['Contents']:
                    file_info = {
                        "filename": obj['Key'].split('/')[-1],
                        "s3_key": obj['Key'],
                        "s3_uri": f"s3://{self.bucket_name}/{obj['Key']}",
                        "size": obj['Size'],
                        "last_modified": obj['LastModified'].isoformat(),
                        "size_mb": round(obj['Size'] / (1024 * 1024), 2)
                    }
                    files.append(file_info)
                
                # Sort by last modified (newest first)
                files.sort(key=lambda x: x['last_modified'], reverse=True)
            
            self.logger.info(f"Found {len(files)} exported ATA result files")
            return files
            
        except Exception as e:
            self.logger.error(f"❌ Error listing S3 files: {e}")
            return []

# Factory function for easy import
def create_s3_ata_exporter(bucket_name: str = None, base_prefix: str = None) -> S3ATAExporter:
    """
    Factory function to create S3ATAExporter instance
    
    Args:
        bucket_name: S3 bucket name (if None, reads from S3_ATA_BUCKET env var)
        base_prefix: Base prefix for S3 keys (if None, reads from S3_ATA_PREFIX env var)
    """
    return S3ATAExporter(bucket_name, base_prefix)

# Convenience function for direct export
def export_ata_results_to_s3(results: List[Dict], analysis_metadata: Dict = None, 
                            bucket_name: str = None, base_prefix: str = None) -> Dict[str, Any]:
    """
    Convenience function to export ATA results to S3
    
    Args:
        results: List of ATA analysis results
        analysis_metadata: Metadata about the analysis
        bucket_name: S3 bucket name (if None, reads from S3_ATA_BUCKET env var)
        base_prefix: Base prefix for S3 keys (if None, reads from S3_ATA_PREFIX env var)
        
    Returns:
        Dict with export status and S3 details
    """
    exporter = S3ATAExporter(bucket_name, base_prefix)
    return exporter.export_ata_results_to_s3(results, analysis_metadata) 