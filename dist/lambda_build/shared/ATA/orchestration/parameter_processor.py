"""
Handles parameter processing and validation for ATA analysis
Ensures all parameters are properly formatted and validated

Key responsibilities:
- Extract parameters from various event formats
- Validate required and optional parameters
- Normalize parameter values
- Provide default values
"""

import logging
from typing import Dict, Any

class ParameterProcessor:
    """Handles parameter processing and validation"""
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        # Define required and optional parameters for ATA analysis
        self.required_params = ["feature", "compare_date"]
        self.optional_params = ["platform", "partner", "group", "store_results"]
        self.defaults = {
            "store_results": True
        }

    def extract_parameters(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract and normalize parameters from the event dict.
        Supports API Gateway event formats (queryStringParameters, body, etc.).
        Applies defaults and validates required fields.
        """
        params = {}
        # Support API Gateway event format
        if 'queryStringParameters' in event and event['queryStringParameters']:
            event = event['queryStringParameters']
        elif 'body' in event and event['body']:
            import json as _json
            try:
                body = event['body']
                if isinstance(body, str):
                    event = _json.loads(body)
                elif isinstance(body, dict):
                    event = body
            except Exception:
                self.logger.warning("Could not parse event body as JSON")
        # Extract required parameters
        for key in self.required_params:
            value = event.get(key)
            if value is None:
                raise ValueError(f"Missing required parameter: {key}")
            params[key] = value
        # Extract optional parameters
        for key in self.optional_params:
            params[key] = event.get(key, self.defaults.get(key))
        # Normalize all string values
        for k, v in params.items():
            if isinstance(v, str):
                params[k] = v.strip()
        # Lowercase normalization for certain fields
        # NOTE: Do NOT lowercase partner - VTC has capitalized partners like "Comcast"
        # The data_fetcher will handle partner case conversion for daily_metrics queries
        if params.get("platform"):
            params["platform"] = str(params["platform"]).lower()
        # NOTE: Feature names should preserve original case to match database values
        # if params.get("feature"):
        #     params["feature"] = str(params["feature"]).lower()
        if params.get("group"):
            params["group"] = str(params["group"]).lower()
        return params

    def validate_parameters(self, params: Dict[str, Any]) -> bool:
        """
        Validate parameters for type and value correctness.
        Returns True if valid, raises ValueError otherwise.
        """
        for key in self.required_params:
            if key not in params or params[key] is None or (isinstance(params[key], str) and not params[key].strip()):
                raise ValueError(f"Missing required parameter: {key}")
        # Validate feature
        if not isinstance(params["feature"], str) or not params["feature"].strip():
            raise ValueError("feature must be a non-empty string")
        # Validate platform (if present)
        if params.get("platform") and not isinstance(params["platform"], str):
            raise ValueError("platform must be a string if provided")
        # Validate partner (if present)
        if params.get("partner") and not isinstance(params["partner"], str):
            raise ValueError("partner must be a string if provided")
        # Validate group (if present)
        if params.get("group") and not isinstance(params["group"], str):
            raise ValueError("group must be a string if provided")
        # Validate compare_date (if present)
        if params.get("compare_date"):
            import re
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(params["compare_date"])):
                raise ValueError("compare_date must be in YYYY-MM-DD format")
        # Validate store_results (should be bool)
        for bool_key in ["store_results"]:
            if bool_key in params and not isinstance(params[bool_key], bool):
                # Accept 'true'/'false' strings from API Gateway
                if str(params[bool_key]).lower() == "true":
                    params[bool_key] = True
                elif str(params[bool_key]).lower() == "false":
                    params[bool_key] = False
                else:
                    raise ValueError(f"{bool_key} must be a boolean or 'true'/'false' string")
        return True

    def extract_unique_parameters_from_data(self, data):
        """
        Extract unique parameter codes from DataFrame data.
        This is different from extract_parameters() which handles event validation.
        
        Args:
            data: pandas DataFrame with 'code' column containing parameter names
            
        Returns:
            List of unique parameter codes
        """
        if data is None or data.empty:
            return []
        
        if 'code' not in data.columns:
            self.logger.warning("No 'code' column found in data for parameter extraction")
            return []
        
        unique_params = data['code'].unique().tolist()
        self.logger.info(f"Extracted {len(unique_params)} unique parameters from data")
        return unique_params
