from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_HEALTH = 100
DEFAULT_CARRYING_CAPACITY_KG = 40


@dataclass
class Player:
    id: str
    name: str
    current_room_id: str
    inventory: list[str] = field(default_factory=list)
    facing_direction: str = "north"
    state: dict = field(default_factory=dict)

    def move(self, room_id: str) -> None:
        self.current_room_id = room_id
