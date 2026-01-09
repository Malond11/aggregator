import datetime
import logging

# Module-level logger - respects CLOUDWATCH_LOG_LEVEL when root logger is configured
_logger = logging.getLogger(__name__)


def process_date_fields_in_query(query):
    """Process date fields in MongoDB query to handle different date formats"""
    _logger.debug(f"process_date_fields_in_query called with query: {query}")
    
    if not isinstance(query, dict):
        return query

    processed_query = query.copy()

    # Handle metrics_date field specifically
    if 'metrics_date' in processed_query:
        date_value = processed_query['metrics_date']
        
        # Handle $in operator with array of dates
        if isinstance(date_value, dict) and '$in' in date_value:
            date_list = date_value['$in']
            processed_dates = []
            for date_item in date_list:
                if isinstance(date_item, datetime.datetime):
                    # Already a datetime object, use it directly
                    processed_dates.append(date_item)
                elif isinstance(date_item, str):
                    try:
                        if 'T' in date_item:
                            # ISO format with T separator
                            datetime_obj = datetime.datetime.fromisoformat(date_item.replace('Z', '+00:00'))
                        elif ' ' in date_item and ':' in date_item:
                            # Already has time component (space-separated): "2025-05-11 00:00:00"
                            datetime_obj = datetime.datetime.strptime(date_item, '%Y-%m-%d %H:%M:%S')
                        else:
                            # Simple date format - add time component: "2025-05-11"
                            datetime_obj = datetime.datetime.fromisoformat(f"{date_item}T00:00:00")
                        processed_dates.append(datetime_obj)
                    except ValueError as e:
                        # Log the error for debugging
                        _logger.warning(f"Date conversion error: {e} for date_item: {date_item}")
                        # Keep original string if parsing fails
                        processed_dates.append(date_item)
                else:
                    # For any other type, keep as is
                    processed_dates.append(date_item)
            processed_query['metrics_date'] = {'$in': processed_dates}
        
        # Handle datetime object or simple string date
        elif isinstance(date_value, datetime.datetime):
            # Already a datetime object, use it directly
            processed_query['metrics_date'] = date_value
        elif isinstance(date_value, str):
            try:
                if 'T' in date_value:
                    # ISO format with T separator
                    datetime_obj = datetime.datetime.fromisoformat(date_value.replace('Z', '+00:00'))
                elif ' ' in date_value and ':' in date_value:
                    # Already has time component (space-separated): "2025-05-11 00:00:00"
                    datetime_obj = datetime.datetime.strptime(date_value, '%Y-%m-%d %H:%M:%S')
                else:
                    # Simple date format - add time component: "2025-05-11"
                    datetime_obj = datetime.datetime.fromisoformat(f"{date_value}T00:00:00")
                processed_query['metrics_date'] = datetime_obj
            except ValueError as e:
                # Log the error for debugging
                _logger.warning(f"Date conversion error: {e} for date_value: {date_value}")
                # Keep original string if parsing fails
                pass
    return processed_query