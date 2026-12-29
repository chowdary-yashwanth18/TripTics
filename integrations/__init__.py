# integrations/__init__.py
"""Modular travel provider adapters and centralized integration registry for TripTics."""

from integrations.base_provider import (
    DataTransparencyStatus,
    IntegrationStatus,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRegistry,
    StandardizedRideQuote,
)
from integrations.rapido_adapter import RapidoAdapter
from integrations.uber_adapter import UberAdapter
from integrations.ola_adapter import OlaAdapter
from integrations.hotel_adapter import HotelProviderAdapter
from integrations.location_service import LocationService


def build_default_provider_registry():
    """Creates and populates the default TripTics provider integration registry."""
    registry = ProviderRegistry()
    registry.register(RapidoAdapter())
    registry.register(UberAdapter())
    registry.register(OlaAdapter())
    registry.register(HotelProviderAdapter())
    return registry


__all__ = [
    "IntegrationStatus",
    "DataTransparencyStatus",
    "ProviderCapabilities",
    "StandardizedRideQuote",
    "ProviderAdapter",
    "ProviderRegistry",
    "RapidoAdapter",
    "UberAdapter",
    "OlaAdapter",
    "HotelProviderAdapter",
    "LocationService",
    "build_default_provider_registry",
]
