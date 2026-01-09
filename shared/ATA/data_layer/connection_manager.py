"""
Centralized connection management for all DocumentDB operations
Key improvements:
- Single connection pool for both databases
- Automatic retry with exponential backoff
- Connection health monitoring
- Environment-aware configuration
- DocumentDB certificate management via Lambda layers (no PEM files required)

CRITICAL FIX (2025-08-26):
- Removed tlsCAFile=global-bundle.pem from DOCDB_URI
- ConnectToDB layer handles DocumentDB certificates automatically

NOTE (2025-10-14):
- Migrated from pymongo-layer to ConnectToDB layer
- ConnectToDB provides same pymongo API + optimized bulk operation helpers
- No code changes required - 100% API compatible
"""

from pymongo import MongoClient, errors
from typing import Dict, Any
import os
import logging
import time

class ConnectionManager:
    """
    Enhanced ConnectionManager with multi-database support, retry logic, health monitoring, and connection pooling.
    """
    def __init__(self):
        self._clients = {}  # uri -> MongoClient
        self._databases = {}  # db_name -> Database
        self._collections = {}  # (db_name, collection_name) -> Collection
        self.logger = logging.getLogger(__name__)
        # Connection pooling configuration
        # Changed default from 1 to 30 to match Lambda's concurrency needs
        self.max_pool_size = int(os.environ.get("MONGODB_MAX_POOL_SIZE", 30))
        self.min_pool_size = int(os.environ.get("MONGODB_MIN_POOL_SIZE", 5))
        # Log pool size for debugging
        self.logger.info(
            f"[POOL_CONFIG] maxPoolSize={self.max_pool_size}, minPoolSize={self.min_pool_size} "
            f"(from env: MONGODB_MAX_POOL_SIZE={os.environ.get('MONGODB_MAX_POOL_SIZE', 'NOT SET')})"
        )
        self.retry_config = {
            'max_retries': 3,
            'initial_delay': 1,
            'backoff_factor': 2
        }
        
        # Enhanced environment detection with proper fallback logic
        self.is_production = self._detect_production_environment()
        
        # Smart URI selection with fallback to DOCDB_URI when available
        docdb_uri = os.environ.get("DOCDB_URI")
        mongodb_uri = os.environ.get("MONGODB_URI")
        
        if self.is_production:
            # Production: Use DOCDB_URI
            self.default_uri = docdb_uri
            env_type = "AWS DocumentDB production"
        else:
            # Local development: Use MONGODB_URI, but fallback to DOCDB_URI if available
            self.default_uri = mongodb_uri or docdb_uri
            env_type = "local development"
        
        # Validate that we have a valid URI
        if not self.default_uri:
            available_vars = []
            if docdb_uri:
                available_vars.append("DOCDB_URI")
            if mongodb_uri:
                available_vars.append("MONGODB_URI")
            
            if available_vars:
                # Use any available URI as fallback
                self.default_uri = docdb_uri or mongodb_uri
                self.logger.warning(f"⚠️  Environment detection may be wrong, using fallback URI from {available_vars[0]}")
            else:
                raise ValueError("❌ No MongoDB connection URI available. Set either DOCDB_URI or MONGODB_URI environment variable.")
        
        self.db_uris = {
            "release_hound_2_0": self.default_uri
        }
        self.connection_states = {}  
        
        # Enhanced logging for connection configuration
        db_name = os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0')
        sanitized_uri = self._sanitize_mongodb_uri(self.default_uri)
        self.logger.info(f"📊 MongoDB configuration: environment={env_type}, database={db_name}, uri={sanitized_uri}")
        
        # Log which environment variable is being used
        uri_source = 'DOCDB_URI' if self.default_uri == docdb_uri else 'MONGODB_URI'
        self.logger.info(f"🔗 Using connection URI from: {uri_source}")
        

    def _format_connection_info(self, env_type: str, db_name: str, uri: str) -> str:
        """Format connection information for logging (matches legacy behavior)"""
        sanitized_uri = self._sanitize_mongodb_uri(uri)
        return f"📊 MongoDB configuration: environment={env_type}, database={db_name}, uri={sanitized_uri}"

    def _sanitize_mongodb_uri(self, uri: str) -> str:
        """Sanitize MongoDB URI by masking password (matches legacy behavior)"""
        if not uri:
            return "None"
        
        import re
        pattern = r'mongodb://([^:]+):([^@]+)@([^/]+)'
        
        def replace_credentials(match):
            username = match.group(1)
            password = match.group(2)
            host_part = match.group(3)
            
            masked_username = username[:2] + "*" * (len(username) - 2) if len(username) > 2 else "***"
            masked_password = "*" * len(password)
            
            return f'mongodb://{masked_username}:{masked_password}@{host_part}'
        
        return re.sub(pattern, replace_credentials, uri)

    def _detect_production_environment(self) -> bool:
        """
        Enhanced environment detection for AWS Lambda and DocumentDB
        """
        # Check for AWS Lambda environment indicators first
        if os.environ.get('AWS_LAMBDA_FUNCTION_NAME') or os.environ.get('AWS_EXECUTION_ENV'):
            self.logger.info("🚀 AWS Lambda environment detected")
            return True
        
        docdb_uri = os.environ.get('DOCDB_URI')
        
        # Only consider it production if DOCDB_URI contains actual AWS DocumentDB hostname
        if docdb_uri and ('docdb.amazonaws.com' in docdb_uri or 'cluster-' in docdb_uri):
            self.logger.debug("📊 AWS DocumentDB URI detected in DOCDB_URI")
            return True
        
        # If DOCDB_URI points to localhost or mongodb, it's local development
        if docdb_uri and ('localhost' in docdb_uri or ':27017' in docdb_uri):
            self.logger.debug("🏠 Local MongoDB URI detected in DOCDB_URI")
            return False
            
        # Fallback: check for explicit environment variable
        environment = os.environ.get('ENVIRONMENT', 'local').lower()
        is_prod = environment == 'production'
        self.logger.debug(f"🔍 Environment detection fallback: {environment} -> {'production' if is_prod else 'development'}")
        return is_prod

    def _get_client(self, uri):
        # Validate URI is not None to prevent PyMongo localhost fallback
        if not uri:
            raise ValueError("❌ Connection URI is None. This would cause PyMongo to default to localhost:27017")
        
        if uri in self._clients:
            return self._clients[uri]
        
        self.logger.debug(f"🔌 Establishing new MongoDB connection to: {self._sanitize_mongodb_uri(uri)}")
        
        retries = 0
        delay = self.retry_config['initial_delay']
        while retries < self.retry_config['max_retries']:
            try:
                # Use production-aware connection parameters
                if self.is_production:
                    client = MongoClient(
                        uri, 
                        maxPoolSize=self.max_pool_size, 
                        minPoolSize=self.min_pool_size,
                        maxIdleTimeMS=60000,  # Close idle connections after 60s
                        serverSelectionTimeoutMS=5000,
                        retryWrites=False
                    )
                else:
                    client = MongoClient(
                        uri, 
                        maxPoolSize=self.max_pool_size, 
                        minPoolSize=self.min_pool_size,
                        maxIdleTimeMS=60000,  # Close idle connections after 60s
                        serverSelectionTimeoutMS=5000
                    )
                # Test connection
                client.admin.command('ping')
                self._clients[uri] = client
                sanitized_uri = self._sanitize_mongodb_uri(uri)
                self.logger.info(
                    f"✅ Connected to MongoDB at {sanitized_uri} "
                    f"(maxPoolSize={self.max_pool_size}, minPoolSize={self.min_pool_size})"
                )
                return client
            except errors.ConnectionFailure as e:
                sanitized_uri = self._sanitize_mongodb_uri(uri)
                self.logger.warning(f"MongoDB connection failed (attempt {retries+1}): {e}")
                self.logger.warning(f"🔍 Attempted connection to: {sanitized_uri}")
                time.sleep(delay)
                delay *= self.retry_config['backoff_factor']
                retries += 1
        
        sanitized_uri = self._sanitize_mongodb_uri(uri)
        raise RuntimeError(f"Failed to connect to MongoDB at {sanitized_uri} after {self.retry_config['max_retries']} attempts.")

    def get_database(self, db_name):
        if db_name in self._databases:
            return self._databases[db_name]
        uri = self.db_uris.get(db_name, self.default_uri)
        client = self._get_client(uri)
        db = client[db_name]
        self._databases[db_name] = db
        # Health check
        try:
            db.command('ping')
            self.connection_states[db_name] = True
        except Exception as e:
            self.logger.error(f"Health check failed for {db_name}: {e}")
            self.connection_states[db_name] = False
        return db

    def get_collection(self, db_name, collection_name):
        key = (db_name, collection_name)
        if key in self._collections:
            return self._collections[key]
        db = self.get_database(db_name)
        collection = db[collection_name]
        self._collections[key] = collection
        return collection

    # Get data from stored metrics
    def get_daily_metrics_collection(self):
        db_name = os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0')
        return self.get_collection(db_name, 'daily_metrics')

    def get_vtc_collection(self):
        # Updated to use new database location for VTC data
        db_name = os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0')
        return self.get_collection(db_name, 'vtc')

    def is_healthy(self, db_name):
        """Return True if the last health check for db_name succeeded."""
        return self.connection_states.get(db_name, False)

    def get_client(self):
        """Get the default MongoDB client (for backward compatibility)."""
        return self._get_client(self.default_uri)
    
    def get_connection_pool_stats(self):
        """
        Get connection pool statistics for monitoring.
        Returns dict with pool stats for each client connection.
        """
        stats = {}
        for uri, client in self._clients.items():
            sanitized_uri = self._sanitize_mongodb_uri(uri)
            try:
                # Get server info which includes connection pool data
                server_info = client.server_info()
                # Try to get more detailed stats if available
                admin_db = client.admin
                server_status = admin_db.command("serverStatus", 1)
                connections = server_status.get("connections", {})
                
                stats[sanitized_uri] = {
                    "current": connections.get("current", "N/A"),
                    "available": connections.get("available", "N/A"),
                    "totalCreated": connections.get("totalCreated", "N/A"),
                    "active": connections.get("active", "N/A")
                }
                
                self.logger.info(f"Connection pool stats for {sanitized_uri}: "
                               f"current={stats[sanitized_uri]['current']}, "
                               f"available={stats[sanitized_uri]['available']}")
            except Exception as e:
                # Many drivers don't expose pool stats directly
                stats[sanitized_uri] = {
                    "error": "Stats not available",
                    "message": str(e)
                }
                self.logger.debug(f"Could not get pool stats for {sanitized_uri}: {e}")
        
        return stats
    
    def log_pool_usage(self, operation_name=""):
        """
        Log connection pool usage before/after operations for debugging.
        Call this before and after database operations to track pool usage.
        """
        try:
            stats = self.get_connection_pool_stats()
            if operation_name:
                self.logger.info(f"[POOL_MONITOR] {operation_name}: {stats}")
            else:
                self.logger.info(f"[POOL_MONITOR] Current pool stats: {stats}")
        except Exception as e:
            self.logger.debug(f"[POOL_MONITOR] Could not log pool stats: {e}")
    
    def check_connection_health(self) -> Dict[str, Any]:
        """
        Check connection pool health and warn if approaching limits.
        Returns health status and recommendations.
        """
        health_status = {
            'status': 'healthy',
            'total_connections': 0,
            'warnings': [],
            'stats_by_uri': {}
        }
        
        try:
            stats = self.get_connection_pool_stats()
            
            for uri, pool_stats in stats.items():
                # Try different keys that drivers might use for connection count
                connections_in_use = (
                    pool_stats.get('connections_in_use', 0) or
                    pool_stats.get('current', 0) or
                    pool_stats.get('active', 0)
                )
                
                # Convert to int if it's not already
                if isinstance(connections_in_use, str) and connections_in_use != 'N/A':
                    try:
                        connections_in_use = int(connections_in_use)
                    except:
                        connections_in_use = 0
                elif connections_in_use == 'N/A':
                    connections_in_use = 0
                
                health_status['total_connections'] += connections_in_use
                health_status['stats_by_uri'][self._sanitize_mongodb_uri(uri)] = connections_in_use
                
                # Warn if pool is using more than expected for Lambda
                if connections_in_use > 5:
                    health_status['warnings'].append(
                        f"High connection usage detected: {connections_in_use} connections. "
                        f"Lambda should typically use only 1 connection."
                    )
                    health_status['status'] = 'warning'
            
            # Critical warning for total connections
            if health_status['total_connections'] > 50:
                health_status['warnings'].append(
                    f"CRITICAL: Total connections ({health_status['total_connections']}) "
                    f"exceeds safe threshold for 20 concurrent Lambdas."
                )
                health_status['status'] = 'critical'
                
        except Exception as e:
            self.logger.error(f"Failed to check connection health: {e}")
            health_status['status'] = 'error'
            health_status['warnings'].append(str(e))
        
        return health_status
    
    def close(self, force=False):
        """
        Close all MongoDB connections and clear caches.
        This should be called when shutting down to prevent connection leaks.
        
        Args:
            force: If True, aggressively close connections and clear all state
        """
        self.logger.info(f"Closing all MongoDB connections (force={force})...")
        closed_count = 0
        
        # Close all MongoDB clients
        for uri, client in list(self._clients.items()):  # Use list() to avoid dict modification during iteration
            try:
                client.close()
                closed_count += 1
                sanitized_uri = self._sanitize_mongodb_uri(uri)
                self.logger.debug(f"Closed connection to {sanitized_uri}")
            except Exception as e:
                self.logger.warning(f"Error closing connection: {e}")
                if force:
                    # Force remove even if close failed
                    self.logger.warning(f"Force removing connection despite error")
        
        # Clear all caches
        self._clients.clear()
        self._databases.clear()
        self._collections.clear()
        self.connection_states.clear()
        
        self.logger.info(f"Closed {closed_count} MongoDB connections and cleared all caches")
        
        # If force mode, also reset connection parameters to ensure fresh start
        if force:
            self.logger.info("Force mode: Resetting connection manager state for fresh restart")
            self._clients = {}
            self._databases = {}
            self._collections = {}
            self.connection_states = {}
    
    def __enter__(self):
        """Context manager support for automatic cleanup."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Ensure connections are closed when used as context manager."""
        self.close()
        return False
    
    def __del__(self):
        """
        Destructor to close connections if not already closed.
        This is a safety net but should not be relied upon.
        """
        try:
            if self._clients:
                self.logger.warning("ConnectionManager being destroyed with open connections - closing them now")
                self.close()
        except:
            pass  # Best effort cleanup in destructor
