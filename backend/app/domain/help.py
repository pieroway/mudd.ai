from __future__ import annotations

from collections.abc import Iterable
from typing import TypedDict


class HelpEntry(TypedDict):
    command: str
    description: str


class HelpGroup(TypedDict):
    title: str
    entries: list[HelpEntry]


_BASE_HELP: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "MOVEMENT",
        (
            ("north / n", "Move north."),
            ("south / s", "Move south."),
            ("east / e", "Move east."),
            ("west / w", "Move west."),
            ("up / u", "Move up one level."),
            ("down / d", "Move down one level."),
            (
                "forward",
                "Move forward relative to your facing direction.",
            ),
            (
                "backward / backwards",
                "Move backward relative to your facing direction.",
            ),
            ("left / right", "Turn and move relative to your facing direction."),
        ),
    ),
    (
        "LOOKING AND STATUS",
        (
            ("look / l", "Describe your location, exits, and visible objects."),
            ("examine / inspect <target>", "Examine an object or door."),
            ("look in <container>", "View the contents of an open container."),
            ("inventory / i", "List what you are carrying."),
            ("/who [page]", "List connected players and the roles you can see."),
            ("/whoami", "Show your character's roles, location, health, and carried weight."),
        ),
    ),
    (
        "ITEMS",
        (
            ("take / get <item>", "Pick up a portable item."),
            (
                "take / get <item> from <container>",
                "Retrieve an item from an open container.",
            ),
            ("drop <item>", "Place a carried item in the room."),
            ("hold / release <item>", "Move an item between inventory and your hands."),
            ("wear / wield / remove <item>", "Use a supported equipment slot."),
            ("put <item> on <surface>", "Place a carried object on a surface."),
            ("look on <surface>", "See visible objects resting on a surface."),
            ("search <object|room> / look under <object>", "Discover supported hiding places."),
            ("lock / unlock <object> with <key>", "Use a matching key."),
            ("pick <object> lock", "Attempt a lock using a carried lockpick."),
            ("read <object>", "Read an open, visible document."),
            ("push / pull / move <object>", "Move a supported fixture within the room."),
            ("break / repair <object> with <tool>", "Change object durability with a suitable tool."),
            ("tie / attach <item> to <anchor>", "Secure an attachment."),
            ("untie / detach / climb <item>", "Use a supported attachment."),
            ("sit / lie down / board <object>", "Occupy an appropriate object."),
            ("leave", "Stop occupying an object."),
            ("/rail status / switch <direction>", "Inspect tracks or align a railway switch."),
            ("/rail brake on|off / ride|push|pull <direction>", "Control a minecart on connected tracks."),
            ("pour <source> into <vessel> / fill <vessel> from <source>", "Transfer compatible liquids."),
            ("split <quantity> <stack> / combine <stack> with <stack>", "Manage matching stacks."),
            ("give / spend <quantity> <stack> to <player>", "Transfer a specified quantity."),
            (
                "give <item> to <player>",
                "Give an item to a player in the same room.",
            ),
            (
                "put <item> in <container>",
                "Store a carried item in an open container.",
            ),
            ("open / close <target>", "Open or close a door or container."),
            ("use <item>", "Use a carried item."),
            ("use <tool> on <target>", "Use a carried tool on a world object."),
            (
                "use level <level> teleport orb on <room name or #number>",
                "Teleport with a carried orb. Example: use level 40 teleport orb on Town Square.",
            ),
            (
                "extinguish / douse <item>",
                "Extinguish a carried light source.",
            ),
        ),
    ),
    (
        "OBJECT INTERACTIONS",
        tuple(
            (
                f"{verb} <target> with <tool>",
                f"{description} a supported target.",
            )
            for verb, description in (
                ("wipe", "Clean"),
                ("unlock", "Unlock"),
                ("repair", "Repair"),
                ("light", "Light"),
                ("read", "Read"),
                ("reveal", "Reveal something on"),
            )
        ),
    ),
    (
        "COMMUNICATION",
        (
            ("say <message>", "Speak to everyone in the room."),
            (
                "say to <player> <message>",
                "Speak privately to a player.",
            ),
            ("tell <player> <message>", "Speak privately to a player."),
            ("talk <npc> <message>", "Have a private conversation with an NPC."),
        ),
    ),
    (
        "INTERFACE",
        (
            ("/map show / hide", "Show or hide the map."),
            ("/map expand / collapse", "Change the map size."),
            (
                "/panel inventory show / hide",
                "Show or hide the inventory panel.",
            ),
            ("/theme light / dark / techno", "Change the interface theme."),
            ("/theme compact / normal", "Change the interface margins and padding."),
            ("/ai narration on / off", "Enable or disable optional narration for your account."),
            ("/signout / /quit / /exit", "End your session. Use /logon or /start to reopen the sign-in form."),
            ("/debug on / off", "Show or hide connection diagnostics."),
            ("help", "Display this command reference."),
        ),
    ),
)

_ADMIN_HELP: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "AI ADMINISTRATION",
        (
            (
                "/ai credits add <username> [units]",
                "Grant AI credits; defaults to 50 units.",
            ),
        ),
    ),
    (
        "WORLD BUILDING",
        (
            ("/world generate [options]", "Propose a neighborhood."),
            ("/world insert <direction> --theme \"brief\"", "Propose a new room along an existing outdoor route."),
            ("/item catalogue / spawn / inspect / lock / place / configure", "Author and diagnose item instances; use /item for syntax."),
            ("/world generate building <direction> --floors N --rooms-per-floor N [--main-rooms N] [--basement-levels N] --theme \"brief\"",
             "Propose one complete building, up to 24 rooms."),
            (
                "/world propose <direction> <brief>",
                "Propose one connected room.",
            ),
            ("/world proposals", "List your recent proposals."),
            ("/world preview <id>", "Review a proposal."),
            ("/world approve <id>", "Publish a proposal."),
            ("/world reject <id>", "Reject a proposal."),
            ("/world rename <name>", "Rename the current room."),
            ("/world restrict-teleport on / off", "Allow or block teleport orbs in the current room."),
            (
                "/world describe <description>",
                "Replace the current room description.",
            ),
            (
                '/world interaction <verb> "<tool>" "<target>"',
                "Create a configured object interaction.",
            ),
            ("/world delete <direction>", "Preview deletion of a world branch."),
            (
                "/world confirm-delete <token>",
                "Confirm a previously previewed deletion.",
            ),
        ),
    ),
)


def _groups(
    definitions: Iterable[tuple[str, tuple[tuple[str, str], ...]]],
) -> list[HelpGroup]:
    return [
        {
            "title": title,
            "entries": [
                {"command": command, "description": description}
                for command, description in entries
            ],
        }
        for title, entries in definitions
    ]


def player_help_groups() -> list[HelpGroup]:
    return _groups(_BASE_HELP)


def role_help_groups(*, admin: bool, creator: bool, moderator: bool, god: bool) -> list[HelpGroup]:
    definitions = []
    for title, entries in _ADMIN_HELP:
        if title == "WORLD BUILDING" and creator:
            definitions.append((title, entries if admin else entries[:-2]))
        elif title != "WORLD BUILDING" and admin:
            definitions.append((title, entries))
    if creator or admin or god:
        definitions.append(("TELEPORT", (
            ("/teleport <room name or ID>", "Move your character directly to an existing room."),
            ("/teleport <room> --with <player>, <player>",
             "Bring players from your room. Use double quotes around names containing commas."),
        )))
    if god or admin or creator or moderator:
        orb_entries = [("/orb give <player> <level> <count>", "Give carried orbs to a lower-ranked player.")]
        if god:
            orb_entries.append(("/orb grant <admin> <level> <count>", "Create teleport orbs for an admin."))
        definitions.append(("TELEPORT ORBS", tuple(orb_entries)))
    if moderator:
        definitions.append(("MODERATION", (
            ("/mod warn <player> <message>", "Send a private warning."),
            ("/mod boot <player> <reason>", "End the player's active session."),
            ("/mod announce <message>", "Announce to players in the area."),
        )))
    if admin:
        definitions.append(("UNDERGROUND GENERATION", (
            ("/world generate maze [options]", "Generate a seeded underground maze. Use /world for options."),
        )))
        roles = "admin|moderator|creator" if god else "moderator|creator"
        definitions.append(("ACCOUNT ROLES", (
            ("/role list <username>", "List assigned account roles."),
            (f"/role grant <username> <{roles}>", "Grant an account role."),
            (f"/role revoke <username> <{roles}>", "Revoke an account role."),
        )))
    return _groups(definitions)


def format_help(groups: Iterable[HelpGroup]) -> str:
    lines = ["Available commands", ""]
    for group in groups:
        lines.append(group["title"])
        lines.extend(
            f'{entry["command"]} — {entry["description"]}'
            for entry in group["entries"]
        )
        lines.append("")
    return "\n".join(lines)
