class TortoiseMigrationError(Exception):
    """Base migration error."""


class IncompatibleStateError(TortoiseMigrationError):
    """Raised when a migration operation can't be executed on a given State."""


# Inherits ``ValueError`` so existing ``except ValueError`` handlers continue to work.
class CircularDependencyError(TortoiseMigrationError, ValueError):
    """A cycle was found in the migration dependency graph."""
