"""Deterministic destination and range checks for portable teleport magic."""

from collections import deque
from typing import Any

from app.domain.player import Player
from app.domain.room import Room, parse_room_number


def _reachable(rooms: dict[str, Room], source: str, destination: str, limit: int) -> bool:
    visited = {source}
    pending = deque([(source, 0)])
    while pending:
        room_id, distance = pending.popleft()
        if room_id == destination:
            return True
        if distance == limit:
            continue
        room = rooms[room_id]
        for direction, neighbor in room.exits.items():
            door = room.doors.get(direction)
            if neighbor in visited or rooms[neighbor].conditions.get("teleport_restricted"):
                continue
            if door and (not door.is_open or door.is_hidden or door.is_locked or door.is_jammed):
                continue
            visited.add(neighbor)
            pending.append((neighbor, distance + 1))
    return False


def use_teleport_orb(
    player: Player, rooms: dict[str, Room], discovered: set[str], level: int,
    destination: str | None,
) -> dict[str, Any]:
    if not destination:
        return {"success": False, "output": "Use a teleport orb on a room name or ID."}
    if player.state.get("occupied_item"):
        return {"success": False, "output": "Leave the item you occupy before teleporting."}

    target = " ".join(destination.casefold().split())
    eligible = [room for room in rooms.values() if not room.conditions.get("teleport_restricted")
                and (level == 100 or room.id in discovered)]
    number = parse_room_number(target)
    if number is not None:
        matches = [room for room in eligible if room.number == number]
    else:
        matches = [room for room in eligible if room.id.casefold() == target]
        if not matches:
            matches = [room for room in eligible if " ".join(room.name.casefold().split()) == target]
    if not matches:
        return {"success": False, "output": "No available room matches that name or ID."}
    if len(matches) > 1:
        return {"success": False, "output": "Multiple available rooms share that name. Use a room ID."}
    room = matches[0]
    if level < 100 and not _reachable(rooms, player.current_room_id, room.id, level + 1):
        return {"success": False, "output": "That room is outside this orb's walkable range."}
    player.move(room.id)
    return {"success": True, "output": f"You teleport to {room.name}.", "room_id": room.id}
