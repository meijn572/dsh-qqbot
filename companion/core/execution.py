"""The two execution capabilities offered by the companion host."""

from dataclasses import dataclass, field
from typing import Callable
from uuid import uuid4


@dataclass
class Run:
    kind: str
    prompt: str
    delay_seconds: float = 0
    complete: Callable[[str, str | None], str | None] | None = None
    id: str = field(default_factory=lambda: uuid4().hex)

    def wire(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "prompt": self.prompt, "delaySeconds": self.delay_seconds,
        }


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, str | dict]
    invoke: Callable[..., "Reply"]
    contextual: bool = False

    def wire(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class Reply:
    value: object = None
    runs: tuple[Run, ...] = ()


class Module:
    """Modules participate at the ordinary dialogue boundary and may expose tools."""

    def tools(self) -> tuple[Tool, ...]:
        return ()

    def on_dialogue_completed(self) -> Run | None:
        return None
