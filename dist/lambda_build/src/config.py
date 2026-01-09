"""
Minimal Configuration module for ATA Analysis
Only includes environment variables actually used by the application
"""

import os
from dotenv import load_dotenv

# Load environment variables from .env file if it exists
load_dotenv()

class MinimalConfig:
    """Minimal configuration class with only the variables actually used"""
    
    # =============================================================================
    # Actually Used Environment Variables
    # =============================================================================
    
    # Environment Detection (used in app.py)
    RUN_LOCAL = os.getenv('RUN_LOCAL', 'true').lower() == 'true'
    AWS_EXECUTION_ENV = os.getenv('AWS_EXECUTION_ENV')  # None when running locally
    
    # S3 ATA Export Configuration (used by s3_ata_exporter.py)
    S3_ATA_BUCKET = os.getenv('S3_ATA_BUCKET')  # No default - S3 export disabled if not set
    S3_ATA_PREFIX = os.getenv('S3_ATA_PREFIX')  # No default - empty prefix if not set
    
    # Decision Engine Configuration (used by decision_engine.py)
    # These are mandatory and will cause DecisionEngine initialization to fail if not set
    CONFIG_ATA_STD_MULTIPLIER = os.getenv('CONFIG_ATA_STD_MULTIPLIER')  # 3-sigma rule multiplier (typically 3.0)
    CONFIG_ATA_FREQ_DIFF_THRESHOLD = os.getenv('CONFIG_ATA_FREQ_DIFF_THRESHOLD')  # R.Freq.Diff threshold percentage (typically 5.0)
    CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD = os.getenv('CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD')  # Compare version threshold (typically 10.0)
    CONFIG_ATA_MIN_DEVICE_THRESHOLD = os.getenv('CONFIG_ATA_MIN_DEVICE_THRESHOLD')  # Minimum device count (typically 10)
    
    
    # =============================================================================
    # Helper Methods
    # =============================================================================
    
    def is_local_environment(self):
        """Check if running in local environment (not AWS Lambda)"""
        return self.AWS_EXECUTION_ENV is None or self.RUN_LOCAL
    
    def is_aws_lambda(self):
        """Check if running in AWS Lambda environment"""
        return self.AWS_EXECUTION_ENV is not None and not self.RUN_LOCAL
    
    def s3_export_enabled(self):
        """Check if S3 export is enabled (S3_ATA_BUCKET is set)"""
        return self.S3_ATA_BUCKET is not None
    
    def decision_engine_configured(self):
        """Check if all decision engine environment variables are set"""
        required_vars = [
            self.CONFIG_ATA_STD_MULTIPLIER,
            self.CONFIG_ATA_FREQ_DIFF_THRESHOLD, 
            self.CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD,
            self.CONFIG_ATA_MIN_DEVICE_THRESHOLD
        ]
        return all(var is not None for var in required_vars)
    


# Create a global config instance
config = MinimalConfig()

# =============================================================================
# Direct Access Variables (for backward compatibility if needed)
# =============================================================================

RUN_LOCAL = config.RUN_LOCAL
AWS_EXECUTION_ENV = config.AWS_EXECUTION_ENV
S3_ATA_BUCKET = config.S3_ATA_BUCKET
S3_ATA_PREFIX = config.S3_ATA_PREFIX

# Decision Engine Configuration (for backward compatibility)
CONFIG_ATA_STD_MULTIPLIER = config.CONFIG_ATA_STD_MULTIPLIER
CONFIG_ATA_FREQ_DIFF_THRESHOLD = config.CONFIG_ATA_FREQ_DIFF_THRESHOLD  
CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD = config.CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD
CONFIG_ATA_MIN_DEVICE_THRESHOLD = config.CONFIG_ATA_MIN_DEVICE_THRESHOLD
