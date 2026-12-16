class TortoiseMigrationError(Exception):
    """Base migration error."""


class IncompatibleStateError(TortoiseMigrationError):
    """Raised when a migration operation can't be executed on a given State."""


class CircularDependencyError(TortoiseMigrationError, ValueError):
    """A cycle was found in the migration dependency graph."""

    # Inherits ``ValueError`` so existing ``except ValueError`` handlers continue
    # to work; ``TortoiseMigrationError`` is the broader migration error base.
