from __future__ import annotations

import shlex
from app.domain.directions import DIRECTIONS
from app.commands.items import parse_item_command


def parse_command(raw: str):
    """Parse a raw command string into a simple normalized form."""
    text = (raw or "").strip()
    if not text:
        return {"action": "unknown", "raw": text}

    parts = text.lower().split()
    command = parts[0]
    target = " ".join(parts[1:]) if len(parts) > 1 else None
    if command == "/whoami":
        return {"action": "whoami", "has_arguments": len(parts) > 1}
    if command == "/teleport":
        destination = text.split(maxsplit=1)[1] if len(parts) > 1 else ""
        return {"action": "teleport", "destination": destination}
    if command == "/rail":
        return {"action": "rail", "arguments": parts[1:]}
    if command in {"/role", "/mod", "/orb"}:
        try:
            arguments = shlex.split(text)[1:]
        except ValueError:
            arguments = []
        if arguments:
            arguments[0] = arguments[0].casefold()
        return {"action": command[1:], "arguments": arguments}
    if command == '/item':
        try:
            return {'action': 'item_admin', 'arguments': shlex.split(text)[1:]}
        except ValueError:
            return {'action': 'item_admin', 'arguments': []}
    item_command = parse_item_command(text)
    if item_command is not None:
        return item_command

    if command == "/world":
        description_parts = text.split(maxsplit=2)
        if len(description_parts) >= 2 and description_parts[1].casefold() in {"describe", "rename", "generate", "interaction", "insert"}:
            return {"action": "world_admin", "arguments": [description_parts[1].casefold(), *description_parts[2:]]}
        world_parts = text.split(maxsplit=3)
        arguments = [part.casefold() for part in world_parts[1:3]]
        if len(world_parts) == 4:
            arguments.append(world_parts[3])
        return {"action": "world_admin", "arguments": arguments}

    if command == "/ai":
        try:
            arguments = [part.casefold() for part in shlex.split(text)[1:]]
        except ValueError:
            arguments = []
        return {"action": "ai_settings", "arguments": arguments}

    if command == "talk":
        return {
            "action": "talk",
            "target_npc": parts[1] if len(parts) > 1 else None,
            "message": " ".join(text.split()[2:]) or None,
        }

    if command == "say" and len(parts) > 1 and parts[1] == "to":
        return {
            "action": "tell",
            "target_player": parts[2] if len(parts) > 2 else None,
            "message": " ".join(text.split()[3:]) or None,
            "raw": text,
        }
    if command == "tell":
        return {
            "action": "tell",
            "target_player": parts[1] if len(parts) > 1 else None,
            "message": " ".join(text.split()[2:]) or None,
            "raw": text,
        }
    if command == "say":
        return {
            "action": "say",
            "message": " ".join(text.split()[1:]) or None,
            "raw": text,
        }
    if command in {"who", "/who"}:
        return {
            "action": "who",
            "page": parts[1] if len(parts) == 2 else None,
            "raw": text,
        }
    if command == "give":
        separator = parts.index("to", 1) if "to" in parts[1:] else None
        return {
            "action": "give",
            "target": (
                " ".join(parts[1:separator]) or None
                if separator is not None
                else target
            ),
            "target_player": (
                " ".join(parts[separator + 1 :]) or None
                if separator is not None
                else None
            ),
            "raw": text,
        }


    if command == "put" and len(parts) > 1 and parts[1] == "out":
        return {
            "action": "extinguish",
            "target": " ".join(parts[2:]) or None,
            "raw": text,
        }
    if command in {"extinguish", "douse"}:
        return {"action": "extinguish", "target": target, "raw": text}

    if command in {"look", "l"} and len(parts) > 1 and parts[1] in {"in", "inside"}:
        return {
            "action": "look_in",
            "container": " ".join(parts[2:]) or None,
            "raw": text,
        }

    if command in {"get", "take"} and "from" in parts[1:]:
        separator = parts.index("from", 1)
        return {
            "action": "take_from",
            "target": " ".join(parts[1:separator]) or None,
            "container": " ".join(parts[separator + 1 :]) or None,
            "raw": text,
        }
    if command == "put":
        put_separator: int | None = None
        for index in range(1, len(parts)):
            if parts[index] in {"in", "into"}:
                put_separator = index
                break
        if put_separator is None:
            return {
                "action": "put",
                "target": target,
                "container": None,
                "raw": text,
            }
        return {
            "action": "put",
            "target": " ".join(parts[1:put_separator]) or None,
            "container": " ".join(parts[put_separator + 1 :]) or None,
            "raw": text,
        }

    if command in {"wipe", "unlock", "repair", "light", "read", "reveal"} and "with" in parts[1:]:
        split = parts.index("with", 1)
        return {"action": command, "target": " ".join(parts[1:split]) or None, "tool": " ".join(parts[split + 1:]) or None}
    if command == "use" and "on" in parts[1:]:
        split = parts.index("on", 1)
        return {"action": "interact", "target": " ".join(parts[split + 1:]) or None, "tool": " ".join(parts[1:split]) or None}

    if command in {"look", "l"}:
        return {"action": "look", "raw": text}
    if command in DIRECTIONS:
        return {"action": "move", "direction": DIRECTIONS[command], "raw": text}
    if command in {"inventory", "i"}:
        return {"action": "inventory", "raw": text}
    if command in {"get", "take"}:
        return {"action": "take", "target": target, "raw": text}
    if command == "drop":
        return {"action": "drop", "target": target, "raw": text}
    if command in {"examine", "inspect"}:
        return {"action": "examine", "target": target, "raw": text}
    if command in {"open", "close", "use"}:
        return {"action": command, "target": target, "raw": text}
    if command in {"help"}:
        return {"action": "help", "raw": text}

    return {"action": "unknown", "raw": text, "target": target}
