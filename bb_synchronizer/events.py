"""Events shared by the synchronization engine and its two interfaces."""

from collections.abc import Callable
from dataclasses import dataclass


class SyncError(RuntimeError):
    """An operational error that can be explained to the user."""


@dataclass(frozen=True, slots=True)
class Event:
    """A progress or outcome message with a stable machine-readable kind."""

    kind: str
    message: str


Reporter = Callable[[Event], None]
