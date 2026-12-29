"""Game-level errors."""


class GameError(Exception):
    """Base game error."""


class IncompleteInitialStateError(GameError):
    """Raised when a consumer (e.g. planner) needs a complete GameState.

    The error names every missing field so callers can fix the snapshot.
    """

    def __init__(self, missing_fields: list[str]):
        self.missing_fields = list(missing_fields)
        super().__init__(f"INCOMPLETE_INITIAL_STATE: missing {', '.join(self.missing_fields)}")
