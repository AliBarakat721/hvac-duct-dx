"""Built-in manufacturer adapters.

Adding a manufacturer means adding a module here and registering the class in
:func:`default_adapter_registry`. Nothing in the import engine, the registry, or
the equipment selection engine changes.
"""
from __future__ import annotations

from .al_andalosia import AlAndalosiaAdapter
from .base import AdapterContext, AdapterRegistry, ManufacturerAdapter, mapped
from .carrier import CarrierAdapter
from .generic import GenericAdapter
from .miraco import MiracoAdapter

__all__ = [
    "AdapterContext",
    "AdapterRegistry",
    "AlAndalosiaAdapter",
    "CarrierAdapter",
    "GenericAdapter",
    "ManufacturerAdapter",
    "MiracoAdapter",
    "default_adapter_registry",
    "mapped",
]


def default_adapter_registry() -> AdapterRegistry:
    """Return an adapter registry containing every built-in adapter."""
    return AdapterRegistry([
        CarrierAdapter(),
        MiracoAdapter(),
        AlAndalosiaAdapter(),
        GenericAdapter(),
    ])
