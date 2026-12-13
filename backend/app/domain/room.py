from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Dict
from app.domain.door import Door


def parse_room_number(destination: str) -> int | None:
    if not re.fullmatch(r"#[0-9]{1,10}", destination):
        return None
    number = int(destination[1:])
    return number if 0 < number <= 2_147_483_647 else None


@dataclass
class Room:
    id: str
    name: str
    description: str
    exits: Dict[str, str] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)
    doors: dict[str, Door] = field(default_factory=dict)
    conditions: dict = field(default_factory=dict)
    hidden_doors: dict[str, Door] = field(default_factory=dict)
    number: int | None = None

    def look(self, items_in_room: list[str] | None = None) -> str:
        """Return a human-readable description for the room, including items."""
        if items_in_room is None:
            items_in_room = []

        exits_text = ", ".join(sorted(self.exits.keys())) if self.exits else "none"

        description = f"{self.name}\n{self.description}\nExits: {exits_text}"
        if self.doors:
            description += '\nDoors: ' + ', '.join(
                f"{direction}: {door.name} ({door.status()})"
                for direction, door in sorted(self.doors.items()))

        if items_in_room:
            items_text = ", ".join(items_in_room)
            description += f"\n\nYou see: {items_text}"

        return description
