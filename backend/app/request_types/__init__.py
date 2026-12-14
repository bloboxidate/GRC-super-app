"""Registry of available service request types.

To add a type: add a module with its create schema/handler, register it here,
and add a matching form component in the frontend.
"""
from ..schemas import RequestTypeOut

REQUEST_TYPES: list[RequestTypeOut] = [
    RequestTypeOut(
        key="firewall_access",
        label="Firewall Access Request",
        description="Request new firewall access between a source and destination.",
    ),
]
