"""Domain errors. Interfaces translate these into user-facing messages."""


class DomainError(Exception):
    """A business rule was violated. The message is safe to show to the user."""


class NotFoundError(DomainError):
    """A referenced entity (invoice, client, …) does not exist."""


class ValidationError(DomainError):
    """Input does not satisfy a business invariant."""
