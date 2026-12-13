from __future__ import annotations
from app.domain.directions import HORIZONTAL, resolve_direction
from app.domain.help import format_help, player_help_groups
from app.domain.item_context import find_item, visible, has_light
from app.domain.orb import orb_cooldown, orb_glow, start_orb_cooldown
from app.engine.item_rules import execute_item_command
from app.engine.rail import execute_rail, rail_description
from app.engine.teleport_orb import use_teleport_orb


def _find_item(items, target, player=None, *, room_only=False, owned_only=False, container_id=None, world=None):
    if not target:
        return None

    normalized_target = target.casefold()
    matches = [
            item
            for item in items.values()
            if (item.id.casefold() == normalized_target or item.name.casefold() == normalized_target or normalized_target in {alias.casefold() for alias in item.aliases})
            and (world is None or visible(item, player, world))
            and (player is None or (
                item.container_id == container_id if container_id else
                item.is_in_room(player.current_room_id) if room_only else
                item.owned_by == player.id if owned_only else _is_accessible(item, player)))
    ]
    identifiers = [item for item in matches if item.id.casefold() == normalized_target]
    names = [item for item in matches if item.name.casefold() == normalized_target]
    selected = identifiers or names or matches
    return selected[0] if len(selected) == 1 else None


def _is_accessible(item, player):
    return item is not None and (
        item.is_in_room(player.current_room_id)
        or (item.id in player.inventory and item.owned_by == player.id)
    )


def _door_command(command, player, world, room):
    action = command.get("action")
    if action not in {"open", "close", "examine", "unlock", "pry"}:
        return None
    target = (command.get("target") or "").casefold()
    matches = [door for direction, door in room.doors.items()
               if target in {door.id.casefold(), door.name.casefold(), "door", f"{direction} door"}]
    if not matches:
        return None
    if len(matches) > 1:
        return {"success": False, "output": "Which door? Use its direction, such as open north door."}
    door = matches[0]
    if action == "examine":
        return {"success": True, "output": f"{door.description} It is {door.status()}."}
    if action == "unlock":
        if not door.is_locked:
            return {"success": False, "output": f"The {door.name} is already unlocked."}
        tool = find_item(command.get("tool"), player, world, owned=True)
        if (not tool or tool.state.get("broken") or tool.condition.get("broken")
                or door.lock_id not in tool.relationships.get("opens", [])):
            return {"success": False, "output": f"You need a matching key for the {door.name}."}
        door.is_locked = False
        change = "unlocks"
    elif action == "pry":
        if not door.is_jammed:
            return {"success": False, "output": f"The {door.name} does not need to be pried free."}
        tool = find_item(command.get("tool"), player, world, owned=True)
        if (not tool or tool.state.get("broken") or tool.condition.get("broken")
                or tool.template_id != "tool_crowbar"):
            return {"success": False, "output": f"You need a usable crowbar to free the {door.name}."}
        door.is_jammed = False
        change = "comes free"
    else:
        opened = action == "open"
        if opened and (door.is_locked or door.is_jammed):
            return {"success": False, "output": f"The {door.name} is {door.status()}."}
        if door.is_open == opened:
            return {"success": False, "output": f"The {door.name} is already {door.status()}."}
        door.is_open = opened
        change = f"{action}s"
    notice = f"The {door.name} {change}."
    output = f"You {action} the {door.name}." if action in {"open", "close"} else notice
    return {"success": True, "output": output,
            "_door_rooms": [door.room_id, door.destination_room_id], "_door_notice": notice}


def execute_command(command, player, world):
    """Execute a parsed command against a deterministic test world."""
    action = command.get("action")
    room = world['rooms'][player.current_room_id]
    if action == "rail":
        return execute_rail(command.get("arguments", []), player, world)
    if action in {"use", "interact"}:
        target = command.get("tool" if action == "interact" else "target")
        orb = find_item(target, player, world, owned=True)
        if orb is not None and orb.id in player.inventory and orb.has_capability("teleport"):
            destination = command.get("target") if action == "interact" else None
            if not destination:
                return {
                    "success": False,
                    "output": f"Use: use {orb.name} on <room name or #number>",
                }
            level = orb.capabilities["teleport"]["level"]
            now = world.get("orb_now")
            track_cooldown = now is not None and not world.get("orb_cooldown_exempt", False)
            if track_cooldown:
                remaining, seconds = orb_cooldown(orb, level, now)
                if remaining:
                    return {"success": False, "output": f"The orb will be ready in {remaining} seconds."}
            result = use_teleport_orb(
                player, world["rooms"], world.get("discovered_room_ids", set()),
                level, destination,
            )
            if result["success"]:
                if track_cooldown:
                    start_orb_cooldown(orb, now, seconds)
                glow = orb_glow(level)
                result["_orb_activation"] = f"{glow.capitalize()} light floods the orb. Its pulse quickens."
                result["_orb_id"] = orb.id
                result["output"] += f" The orb fades to a steady {glow} glow."
            return result
    if action in {"give", "drop"}:
        item = find_item(command.get("target"), player, world, owned=True)
        if item is not None and item.has_capability("teleport"):
            if action == "give":
                return {"success": False, "output": "Use /orb give <player> <level> <count> to give teleport orbs."}
            command = {**command, "target": item.id}
    if action in {"unlock", "pry"}:
        door_result = _door_command(command, player, world, room)
        if door_result is not None:
            return door_result
    extended = execute_item_command(command, player, world)
    if extended is not None:
        if extended.get('success'):
            world.setdefault('item_events', []).append({'action': action, 'player_id': player.id,
                                                        'target': command.get('target')})
        return extended
    if action in {"open", "close", "examine"}:
        door_result = _door_command(command, player, world, room)
        if door_result is not None:
            return door_result

    if action == "look":
        room = world["rooms"][player.current_room_id]
        # Find items in this room
        items_here = [
            item.name for item in world["items"].values()
            if item.is_in_room(player.current_room_id) and visible(item, player, world)
        ]
        output = room.look(items_here)
        output += rail_description(room, player, world)
        output += f"\nFacing: {player.facing_direction}."
        has_lit_light = any(
            item.owned_by == player.id and item.is_light_source and item.is_lit
            for item in world["items"].values()
        )
        if has_lit_light and room.exits:
            distant_rooms = ", ".join(
                f"{direction}: {world['rooms'][destination_id].name}"
                for direction, destination_id in sorted(room.exits.items())
            )
            output += f"\nTorchlight reaches farther. Beyond the exits: {distant_rooms}."
        return {"success": True, "output": output, "room_id": room.id}

    if action == "look_in":
        container_target = command.get("container")
        if not container_target:
            return {"success": False, "output": "Usage: look in <container>."}

        container = _find_item(world["items"], container_target, player, world=world)
        if not _is_accessible(container, player):
            return {
                "success": False,
                "output": f"You do not see a {container_target} here.",
            }
        if not container.can_open:
            return {"success": False, "output": f"The {container.name} is not a container."}
        if not container.is_open:
            return {"success": False, "output": f"The {container.name} is closed."}

        contents = sorted(
            item.name for item in world["items"].values() if item.container_id == container.id and visible(item, player, world)
        )
        if not contents:
            return {"success": True, "output": f"The {container.name} is empty."}
        return {
            "success": True,
            "output": f"The {container.name} contains: {', '.join(contents)}.",
        }

    if action == "move":
        if player.state.get('occupied_item'):
            return {'success': False, 'output': 'Leave your current place before moving.'}
        direction = resolve_direction(command.get("direction", ""), player.facing_direction)
        room = world["rooms"][player.current_room_id]
        next_room_id = room.exits.get(direction)
        if not next_room_id:
            return {"success": False, "output": f"You cannot go {direction} from here.", "room_id": room.id}
        if direction in room.doors and not room.doors[direction].is_open:
            return {'success': False, 'output': f'The {room.doors[direction].name} is closed. Use open {direction} door.', 'room_id': room.id}

        player.move(next_room_id)
        if direction in HORIZONTAL:
            player.facing_direction = direction
        destination = world["rooms"][next_room_id]
        # Find items in destination room
        items_here = [
            item.name for item in world["items"].values()
            if item.is_in_room(next_room_id) and visible(item, player, world)
        ]
        extinguished = []
        for item in world["items"].values():
            if (
                item.owned_by == player.id
                and item.is_light_source
                and item.is_lit
                and item.fuel_remaining is not None
            ):
                item.fuel_remaining -= 1
                if item.fuel_remaining == 0:
                    item.is_lit = False
                    extinguished.append(item.name)

        output = f"You move {direction}.\n{destination.look(items_here)}"
        if not has_light(player, world):
            output = f'You move {direction}.\nIt is too dark to make out your surroundings.'
        output += f"\nFacing: {player.facing_direction}."
        for item_name in sorted(extinguished):
            output += f"\nThe {item_name} sputters out."

        return {
            "success": True,
            "output": output,
            "room_id": destination.id,
        }

    if action == "inventory":
        names = [world['items'][item_id].name for item_id in player.inventory]
        return {"success": True, "output": f"Inventory: {', '.join(names) if names else 'empty'}"}

    if action == "take":
        target = command.get("target")
        if not target:
            return {"success": False, "output": "Take what?"}

        item = _find_item(world["items"], target, player, room_only=True, world=world)
        if item is None or not item.is_in_room(player.current_room_id):
            return {"success": False, "output": f"You do not see a {target} here."}

        if not item.portable:
            return {'success': False, 'output': f'The {item.name} is fixed in place.'}
        item.take_by(player.id)
        player.inventory.append(item.id)
        return {"success": True, "output": f"You take the {item.name}."}

    if action == "drop":
        target = command.get("target")
        if not target:
            return {"success": False, "output": "Drop what?"}

        item = _find_item(world["items"], target, player, owned_only=True, world=world)
        if item is None or item.id not in player.inventory or item.owned_by != player.id:
            return {"success": False, "output": f"You are not carrying a {target}."}

        was_lit = item.is_light_source and item.is_lit
        if was_lit:
            item.is_lit = False
        player.inventory.remove(item.id)
        item.drop_in(player.current_room_id)
        output = f"You drop the {item.name}."
        if was_lit:
            output += " It goes out."
        return {"success": True, "output": output}

    if action == "give":
        target = command.get("target")
        target_player_name = command.get("target_player")
        if not target or not target_player_name:
            return {
                "success": False,
                "output": "Usage: give <item> to <player>.",
            }

        recipient = next(
            (
                candidate
                for candidate in world["players"].values()
                if candidate.name.casefold() == target_player_name.casefold()
            ),
            None,
        )
        if recipient is None:
            return {"success": False, "output": f"{target_player_name} is not here."}
        if recipient.id == player.id:
            return {"success": False, "output": "You cannot give an item to yourself."}
        if recipient.current_room_id != player.current_room_id:
            return {"success": False, "output": f"{recipient.name} is not here."}

        item = _find_item(world["items"], target, player, owned_only=True, world=world)
        if item is None or item.id not in player.inventory or item.owned_by != player.id:
            return {"success": False, "output": f"You are not carrying a {target}."}
        if item.is_light_source and item.is_lit:
            item.is_lit = False

        player.inventory.remove(item.id)
        recipient.inventory.append(item.id)
        item.take_by(recipient.id)
        if item.template_id:
            item.relationships['owner'] = recipient.id
        return {
            "success": True,
            "output": f"You give the {item.name} to {recipient.name}.",
            "recipient_output": f"{player.name} gives you the {item.name}.",
            "recipient_id": recipient.id,
        }

    if action == "put":
        target = command.get("target")
        container_target = command.get("container")
        if not target or not container_target:
            return {"success": False, "output": "Usage: put <item> in <container>."}

        item = _find_item(world["items"], target, player, owned_only=True, world=world)
        if item is None or item.id not in player.inventory or item.owned_by != player.id:
            return {"success": False, "output": f"You are not carrying a {target}."}

        container = _find_item(world["items"], container_target, player, world=world)
        if not _is_accessible(container, player):
            return {
                "success": False,
                "output": f"You do not see a {container_target} here.",
            }
        if item.id == container.id:
            return {"success": False, "output": f"You cannot put the {item.name} inside itself."}
        if not container.can_open:
            return {"success": False, "output": f"The {container.name} is not a container."}
        if not container.is_open:
            return {"success": False, "output": f"The {container.name} is closed."}
        if item.is_light_source and item.is_lit:
            return {
                "success": False,
                "output": (
                    f"You must extinguish the {item.name} before putting it "
                    f"in the {container.name}."
                ),
            }

        player.inventory.remove(item.id)
        item.put_in(container.id)
        return {
            "success": True,
            "output": f"You put the {item.name} in the {container.name}.",
        }

    if action == "take_from":
        target = command.get("target")
        container_target = command.get("container")
        if not target or not container_target:
            return {"success": False, "output": "Usage: take <item> from <container>."}

        container = _find_item(world["items"], container_target, player, world=world)
        if not _is_accessible(container, player):
            return {
                "success": False,
                "output": f"You do not see a {container_target} here.",
            }
        if not container.can_open:
            return {"success": False, "output": f"The {container.name} is not a container."}
        if not container.is_open:
            return {"success": False, "output": f"The {container.name} is closed."}

        item = _find_item(world["items"], target, player, container_id=container.id, world=world)
        if item is None or item.container_id != container.id:
            return {
                "success": False,
                "output": f"There is no {target} in the {container.name}.",
            }

        if not item.portable:
            return {'success': False, 'output': f'The {item.name} is fixed in place.'}
        item.take_by(player.id)
        player.inventory.append(item.id)
        return {
            "success": True,
            "output": f"You take the {item.name} from the {container.name}.",
        }

    if action == "examine":
        target = command.get("target")
        if not target:
            return {"success": False, "output": "Examine what?"}

        item = _find_item(world["items"], target, player, world=world)
        item_is_accessible = _is_accessible(item, player)
        if not item_is_accessible:
            return {"success": False, "output": f"You do not see a {target} here."}

        output = item.description
        contains_items = any(
            contained_item.container_id == item.id
            for contained_item in world["items"].values()
        )
        if item.can_open and not item.is_open and contains_items:
            output += (
                " It seems heavier than you might expect, and something rattles "
                "inside when you shake it."
            )
        if item.interaction_state:
            output += f" It has been {item.interaction_state}."

        if item.is_light_source:
            light_description = (
                "Its flame flickers" if item.is_lit else "It is not lit"
            )
            if item.fuel_remaining is None:
                fuel_description = "does not require fuel"
            elif item.fuel_remaining == 0:
                fuel_description = "is out of fuel"
            elif item.fuel_remaining <= 5:
                fuel_description = "is running low on fuel"
            elif item.fuel_remaining <= 10:
                fuel_description = "has some fuel remaining"
            else:
                fuel_description = "has plenty of fuel remaining"
            output += f" {light_description} and {fuel_description}."

        return {"success": True, "output": output}

    if action in {"open", "close"}:
        target = command.get("target")
        verb = action.capitalize()
        if not target:
            return {"success": False, "output": f"{verb} what?"}

        item = _find_item(world["items"], target, player, world=world)
        item_is_accessible = _is_accessible(item, player)
        if not item_is_accessible:
            return {"success": False, "output": f"You do not see a {target} here."}
        if not item.can_open:
            return {"success": False, "output": f"The {item.name} cannot be opened."}
        if action == "open" and item.is_open:
            return {"success": False, "output": f"The {item.name} is already open."}
        if action == "close" and not item.is_open:
            return {"success": False, "output": f"The {item.name} is already closed."}

        item.is_open = action == "open"
        return {"success": True, "output": f"You {action} the {item.name}."}

    if action in {"wipe", "unlock", "repair", "light", "read", "reveal", "interact"}:
        target, tool = command.get("target"), command.get("tool")
        item = _find_item(world["items"], tool, player, owned_only=True, world=world)
        surface = _find_item(world["items"], target, player, room_only=True, world=world)
        if item is None or item.id not in player.inventory:
            return {"success": False, "output": f"You need to be carrying the {tool} to wipe with it."}
        if surface is None:
            return {"success": False, "output": f"You do not see a {target} here."}
        verb = item.interaction_verb or ("wipe" if action == "wipe" else None)
        if item.interaction_target_id != surface.id:
            item = next((candidate for candidate in world["items"].values() if candidate.name.casefold() == str(tool).casefold() and candidate.owned_by == player.id and candidate.interaction_target_id == surface.id and visible(candidate, player, world)), item)
            verb = item.interaction_verb or ("wipe" if action == "wipe" else None)
        if item.interaction_target_id != surface.id or verb is None or (action != "interact" and verb != action):
            return {"success": False, "output": f"The {item.name} cannot be used on the {surface.name}."}
        completed = {"wipe": "wiped", "unlock": "unlocked", "repair": "repaired", "light": "lit", "read": "read", "reveal": "revealed"}[verb]
        if surface.interaction_state == completed:
            return {"success": False, "output": f"The {surface.name} is already clean."}
        surface.is_clean = verb == "wipe"
        surface.interaction_state = completed
        return {"success": True, "output": f"You {verb} the {surface.name} with the {item.name}."}
    if action == "use":
        target = command.get("target")
        if not target:
            return {"success": False, "output": "Use what?"}

        item = _find_item(world["items"], target, player, owned_only=True, world=world)
        if item is None or item.id not in player.inventory or item.owned_by != player.id:
            return {
                "success": False,
                "output": f"You need to be carrying the {target} to use it.",
            }
        if not item.can_use:
            return {"success": False, "output": f"The {item.name} cannot be used."}

        if item.interaction_state:
            output += f" It has been {item.interaction_state}."

        if item.is_light_source:
            if item.is_lit:
                return {"success": False, "output": f"The {item.name} is already lit."}
            if item.fuel_remaining == 0:
                return {"success": False, "output": f"The {item.name} is out of fuel."}
            item.is_lit = True

        return {"success": True, "output": item.use_message or f"You use the {item.name}."}

    if action == "extinguish":
        target = command.get("target")
        if not target:
            return {"success": False, "output": "Extinguish what?"}

        item = _find_item(world["items"], target, player, owned_only=True, world=world)
        if item is None or item.id not in player.inventory or item.owned_by != player.id:
            return {
                "success": False,
                "output": f"You need to be carrying the {target} to extinguish it.",
            }
        if not item.is_light_source:
            return {"success": False, "output": f"The {item.name} is not a light source."}
        if not item.is_lit:
            return {"success": False, "output": f"The {item.name} is not lit."}

        item.is_lit = False
        return {"success": True, "output": f"You extinguish the {item.name}."}

    if action == "help":
        help_groups = player_help_groups()
        return {
            "success": True,
            "output": format_help(help_groups),
            "help_groups": help_groups,
        }

    return {"success": False, "output": "Unknown command."}
