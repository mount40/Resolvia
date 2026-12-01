"""Email channel.

Submodules are imported explicitly (from .mail import outbound) rather than
re-exported here, so that inbound.py can depend on the case service without
creating an import cycle.
"""
