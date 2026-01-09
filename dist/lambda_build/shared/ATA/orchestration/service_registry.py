"""
Service Registry for dependency injection in the pipeline architecture.

This module provides a centralized registry for managing services and their
dependencies throughout the pipeline execution.
"""

from typing import Any, Callable, Dict, Optional


class ServiceRegistry:
    """Manages dependency injection for pipeline steps."""
    
    def __init__(self):
        """Initialize the service registry with empty containers."""
        self._services: Dict[str, Any] = {}
        self._factories: Dict[str, Callable] = {}
    
    def register_service(self, name: str, service: Any) -> None:
        """
        Register a singleton service instance.
        
        Args:
            name: The name to register the service under
            service: The service instance to register
        """
        if name in self._services or name in self._factories:
            raise ValueError(f"Service '{name}' is already registered")
        self._services[name] = service
    
    def register_factory(self, name: str, factory: Callable) -> None:
        """
        Register a factory function for creating service instances.
        
        Args:
            name: The name to register the factory under
            factory: A callable that returns a service instance
        """
        if name in self._services or name in self._factories:
            raise ValueError(f"Factory '{name}' is already registered")
        self._factories[name] = factory
    
    def get_service(self, name: str) -> Any:
        """
        Retrieve a service by name.
        
        Args:
            name: The name of the service to retrieve
            
        Returns:
            The service instance
            
        Raises:
            KeyError: If the service is not registered
        """
        if name in self._services:
            return self._services[name]
        elif name in self._factories:
            # Create and cache the service instance
            service = self._factories[name]()
            self._services[name] = service
            return service
        raise KeyError(f"Service '{name}' not registered")
    
    def has_service(self, name: str) -> bool:
        """
        Check if a service is registered.
        
        Args:
            name: The name of the service to check
            
        Returns:
            True if the service is registered, False otherwise
        """
        return name in self._services or name in self._factories
    
    def list_services(self) -> Dict[str, str]:
        """
        List all registered services and their types.
        
        Returns:
            Dictionary mapping service names to their types
        """
        result = {}
        for name, service in self._services.items():
            result[name] = f"Instance: {type(service).__name__}"
        for name in self._factories:
            result[name] = "Factory (not instantiated)"
        return result
    
    def clear(self) -> None:
        """Clear all registered services and factories."""
        self._services.clear()
        self._factories.clear()