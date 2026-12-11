from dataclasses import dataclass
from typing import Callable, Any

@dataclass(frozen=True)
class Tool:
    name: str
    workflow: str
    description: str
    # Read tools return response text/data. Action prepare returns a validated payload + summary.
    prepare: Callable[..., dict[str, Any]]
    execute: Callable[..., dict[str, Any]] | None = None

    @property
    def is_action(self): return self.execute is not None
