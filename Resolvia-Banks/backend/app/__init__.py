"""Resolvia backend package.

Imported before any submodule, so process-wide setup that must happen first
lives here.
"""

from __future__ import annotations

import email_validator

# Addresses in this demo use the RFC 2606 reserved TLDs (.invalid, .test,
# .example), chosen precisely because they can never resolve and so cannot
# reach a real mailbox by accident. email-validator rejects those by default
# as special-use domains, which would make the safest possible addresses the
# only ones the app refuses. Deliverability is never checked here in any case
# — the default transports write to disk.
for _reserved in ("invalid", "test", "example", "localhost"):
    if _reserved in email_validator.SPECIAL_USE_DOMAIN_NAMES:
        email_validator.SPECIAL_USE_DOMAIN_NAMES.remove(_reserved)
