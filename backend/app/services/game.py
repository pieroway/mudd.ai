from __future__ import annotations

import asyncio
import csv
import re
from datetime import datetime, timezone
from secrets import choice
from typing import Any
from collections.abc import Awaitable, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.models import InterpretCommandRequest, InterpretCommandResponse
from app.ai.narration import NARRATED_ACTIONS, NarrationRequest
from app.ai.provider import AIProvider, AIProviderError
from app.commands.parser import parse_command
from app.db import get_session_factory
from app.domain.player import DEFAULT_CARRYING_CAPACITY_KG, DEFAULT_HEALTH, Player
from app.domain.client_state import ClientState
from app.domain.room import Room, parse_room_number
from app.domain.directions import resolve_direction
from app.domain.help import format_help, role_help_groups
from app.engine.executor import execute_command
from app.engine.item_rules import ITEM_MUTATIONS, carried_weight
from app.repositories.game import GameRepository
from app.repositories.world_proposals import WorldProposalRepository
from app.services.ai_usage import reserve_attempt, usage_status
from app.services.ai_credits import grant_credits
from app.models import AccountRecord, ItemRecord, PlayerRecord, RoomRecord
from app.services.ai_preferences import configure_narration, narration_allowed
from app.services.moderation import moderate
from app.services.roles import account_roles, role_command
from app.repositories.npc import NPCRepository
from app.services.npc import NPCService
from app.services.world_generation import WorldGenerationService
from app.services.orbs import distribute_orbs


class UsernameInUseError(ValueError):
    pass


class InvalidUsernameError(ValueError):
    pass


SELF_TALK_RESPONSES = (
    "Stop talking to yourself. You are putting off crazy vibes.",
    "You whisper to yourself. Somehow, you still look surprised by the reply.",
    "Talking to yourself again? The room is beginning to worry.",
    "You address yourself with great importance. Nobody is impressed.",
    "Your private conversation with yourself remains extremely private.",
    "You tell yourself a secret you already knew. Remarkable work.",
)


def normalize_username(username: str) -> tuple[str, str]:
    display_name = username.strip()
    if not display_name:
        raise InvalidUsernameError("Username is required.")
    if len(display_name) > 50:
        raise InvalidUsernameError("Username must be 50 characters or fewer.")
    return display_name, display_name.casefold()


class GameService:
    """Coordinate persistent players with transactional game commands."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        ai_provider: AIProvider | None = None,
        ai_command_timeout_seconds: float = 5.0,
        ai_daily_request_limit: int = 50,
        narration_enabled: bool = False,
        npc_provider: AIProvider | None = None,
        world_provider: AIProvider | None = None,
        ai_neighborhood_timeout_seconds: float = 60,
    ) -> None:
        self.session_factory = session_factory or get_session_factory()
        self.ai_provider = ai_provider
        self.ai_command_timeout_seconds = ai_command_timeout_seconds
        self.ai_daily_request_limit = ai_daily_request_limit
        self.narration_enabled = narration_enabled
        self.npc_service = NPCService(
            self.session_factory, npc_provider,
            timeout_seconds=ai_command_timeout_seconds, daily_request_limit=ai_daily_request_limit,
        )
        self.world_service = WorldGenerationService(
            self.session_factory, world_provider, timeout_seconds=ai_command_timeout_seconds,
            daily_request_limit=ai_daily_request_limit,
            neighborhood_timeout_seconds=ai_neighborhood_timeout_seconds,
        )
        self._session_players: dict[str, str] = {}
        self._session_usernames: dict[str, str] = {}
        self._active_usernames: set[str] = set()
        self._connection_lock = asyncio.Lock()
        self._command_lock = asyncio.Lock()

    async def connect_player(
        self, session_id: str, username: str, *, player_id: str | None = None
    ) -> Player:
        display_name, normalized_username = normalize_username(username)
        async with self._connection_lock:
            if normalized_username in self._active_usernames:
                raise UsernameInUseError("That username is already connected.")

            async with self.session_factory() as session:
                async with session.begin():
                    repository = GameRepository(session)
                    if player_id is None:
                        # Internal deterministic fixtures; network callers supply authenticated ID.
                        player_record = await repository.get_or_create_player(
                            display_name, normalized_username
                        )
                        player_id = player_record.id
                    player = await repository.load_player(player_id)
                    await repository.discover_room(player.id, player.current_room_id)

            self._session_players[session_id] = player.id
            self._session_usernames[session_id] = normalized_username
            self._active_usernames.add(normalized_username)
            return player

    async def disconnect_player(self, session_id: str) -> None:
        async with self._connection_lock:
            self._session_players.pop(session_id, None)
            normalized_username = self._session_usernames.pop(session_id, None)
            if normalized_username is not None:
                self._active_usernames.discard(normalized_username)

    async def execute(
        self,
        session_id: str,
        raw_command: str,
        *,
        authorization_check: Callable[[], Awaitable[bool]] | None = None,
        account_id: str | None = None,
        announce_orb: Callable[[str], Awaitable[bool]] | None = None,
    ) -> dict[str, Any]:
        player_id = self._session_players.get(session_id)
        if player_id is None:
            raise KeyError(f"No active player session: {session_id}")

        command = parse_command(raw_command)
        command_source = "classic"
        if command.get("action") == "orb":
            async def may_distribute() -> bool:
                return self._session_players.get(session_id) == player_id and (
                    authorization_check is None or await authorization_check()
                )

            async with self._command_lock:
                result = await distribute_orbs(
                    self.session_factory, account_id, player_id, command["arguments"], may_distribute
                )
            recipient = result.pop("_orb_recipient", None)
            notice = result.pop("_orb_notice", None)
            if recipient and notice:
                result["events"] = [{"session_id": sid, "text": notice}
                                    for sid, pid in self._session_players.items() if pid == recipient]
            return {**result, "metadata": {"command_source": command_source}}
        if command.get("action") == "teleport":
            async with self._command_lock, self._connection_lock:
                result = await self._teleport(session_id, player_id, account_id,
                                              command["destination"], authorization_check)
            return {**result, "metadata": {"command_source": command_source}}
        if command.get("action") in {"role", "mod"}:
            if authorization_check is not None and not await authorization_check():
                return {"success": False, "output": "Session expired. Please sign in again."}
            if command["action"] == "role":
                return await role_command(self.session_factory, account_id, command["arguments"])
            return await moderate(self.session_factory, account_id, session_id,
                                  dict(self._session_players), command["arguments"])
        if command.get('action') == 'item_admin':
            from app.services.items import execute as execute_items

            async def may_edit_items():
                return self._session_players.get(session_id) == player_id and (
                    authorization_check is None or await authorization_check())

            return await execute_items(self.session_factory, player_id, account_id,
                                       command['arguments'], may_edit_items)
        if command.get("action") == "world_admin":
            async def may_build() -> bool:
                return self._session_players.get(session_id) == player_id and (
                    authorization_check is None or await authorization_check())

            result = await self.world_service.execute(
                player_id, command["arguments"], account_id=account_id, authorization_check=may_build)
            source = result.pop("_world_source", None)
            direction = result.pop("_world_direction", None)
            notice = result.pop("_world_notice", None)
            if source is not None:
                active_sessions = dict(self._session_players)
                async with self.session_factory() as session:
                    players = await GameRepository(session).load_players(list(active_sessions.values()))
                present = {p.id for p in players if p.current_room_id == source}
                result["events"] = [{"session_id": sid,
                    "text": notice or f"A new exit {direction} is available. Use look to view the room."}
                    for sid, pid in active_sessions.items() if pid in present and sid != session_id]
            result["metadata"] = {"command_source": "classic"}
            return result
        if command.get("action") == "talk":
            async def may_talk() -> bool:
                return self._session_players.get(session_id) == player_id and (
                    authorization_check is None or await authorization_check()
                )

            result = await self.npc_service.talk(
                player_id, command.get("target_npc"), command.get("message"),
                account_id=account_id, authorization_check=may_talk,
            )
            result["metadata"] = {"command_source": "classic"}
            return result
        if command.get("action") == "ai_settings":
            if authorization_check is not None and not await authorization_check():
                return {"success": False, "output": "Session expired. Please sign in again."}
            if command["arguments"][:1] == ["credits"]:
                granted = await grant_credits(
                    self.session_factory, account_id, command["arguments"],
                    authorization_check=authorization_check,
                )
                recipient_player = granted.pop("_credit_recipient_player_id", None)
                recipient_account = granted.pop("_credit_recipient_account_id", None)
                units = granted.pop("_credit_units", None)
                if granted["success"] and isinstance(recipient_account, str):
                    granted["events"] = [{
                        "session_id": target_session,
                        "text": f"An admin added {units} AI credits to your account.",
                        "ai_usage": await usage_status(
                            self.session_factory, recipient_account, self.ai_daily_request_limit,
                        ),
                    } for target_session, target_player in list(self._session_players.items())
                        if target_player == recipient_player and target_session != session_id]
                return {**granted, "metadata": {"command_source": "classic"}}
            configured = await configure_narration(
                self.session_factory, account_id, command["arguments"],
                available=self.narration_enabled,
            )
            return {**configured, "metadata": {"command_source": "classic"}}
        if command.get("action") == "unknown" and self.ai_provider is not None:
            command_source = "ai"
            if authorization_check is not None and not await authorization_check():
                return {"success": False, "output": "Session expired. Please sign in again."}
            if account_id is not None and not await reserve_attempt(
                self.session_factory, account_id, self.ai_daily_request_limit
            ):
                return {
                    "success": False,
                    "output": "Daily AI allowance exhausted. It resets at 00:00 UTC. "
                    "Classic commands still work; type 'help' to see them.",
                    "metadata": {"command_source": command_source},
                }
            try:
                proposed = await asyncio.wait_for(
                    self.ai_provider.interpret_command(
                        InterpretCommandRequest(raw_input=raw_command)
                    ),
                    timeout=self.ai_command_timeout_seconds,
                )
                validated = InterpretCommandResponse.model_validate(proposed)
            except (AIProviderError, TimeoutError, ValidationError):
                return {
                    "success": False,
                    "output": (
                        "I couldn't interpret that command. " "Try 'help' for available commands."
                    ),
                    "metadata": {"command_source": command_source},
                }
            command = validated.command.model_dump(exclude_none=True)
        if announce_orb is not None and command.get("action") == "interact":
            if authorization_check is None or await authorization_check():
                async with self._command_lock:
                    preview = await self._execute_locked(
                        session_id, player_id, command, account_id=account_id, orb_preview=True,
                    )
                if activation := preview.get("_orb_activation"):
                    if not await announce_orb(activation):
                        return {"success": False, "output": "The orb settles without moving you."}
                    command = {**command, "tool": preview["_orb_id"], "_orb_source": preview["_orb_source"]}
        async with self._command_lock:
            if authorization_check is not None and not await authorization_check():
                return {
                    "success": False,
                    "output": "Session expired. Please sign in again.",
                    "metadata": {"command_source": command_source},
                }
            narrate = self.narration_enabled and (
                account_id is None or await narration_allowed(self.session_factory, account_id)
            )
            result = await self._execute_locked(
                session_id, player_id, command, narrate=narrate, account_id=account_id
            )
        activation = result.pop("_orb_activation", None)
        result.pop("_orb_id", None)
        if activation and "_orb_source" not in command:
            result["output"] = f"{activation}\n{result['output']}"
        result["metadata"] = {"command_source": command_source}
        if command.get("action") == "help" and account_id is not None:
            async with self.session_factory() as session:
                account = await session.get(AccountRecord, account_id)
            if account is not None:
                groups = [*result.get("help_groups", []), *role_help_groups(
                    admin=account.is_admin, creator=account.can_create,
                    moderator=account.can_moderate, god=account.is_god)]
                result["help_groups"] = groups
                result["output"] = format_help(groups)
        return result

    async def _teleport(
        self, session_id: str, player_id: str, account_id: str | None, destination: str,
        authorization_check: Callable[[], Awaitable[bool]] | None,
    ) -> dict[str, Any]:
        if account_id is None:
            return {"success": False, "output": "Teleport requires creator or admin access."}
        usage = "Usage: /teleport <room name or ID> [--with <player>, <player>]."
        async with self.session_factory() as session, session.begin():
            world = WorldProposalRepository(session)
            player = await world.creator_player(account_id, player_id)
            if player is None:
                return {"success": False, "output": "Teleport requires creator or admin access."}
            if not destination:
                return {"success": False, "output": usage}
            if player.state_data.get("occupied_item"):
                return {"success": False, "output": "Leave the item you occupy before teleporting."}
            companions: list[tuple[str, PlayerRecord]] = []
            parts = re.split(r"\s+--with(?:\s+|$)", destination, maxsplit=1, flags=re.IGNORECASE)
            # A complete room name or ID, even one containing the option text, takes precedence.
            if len(parts) == 2 and not await self._teleport_room_matches(session, destination):
                destination, names = parts
                try:
                    names_list = next(csv.reader([names], skipinitialspace=True, strict=True))
                except csv.Error:
                    return {"success": False, "output": usage}
                requested = list(dict.fromkeys(name.strip().casefold() for name in names_list))
                if not requested or "" in requested:
                    return {"success": False, "output": usage}
                online = {name: sid for sid, name in self._session_usernames.items() if sid != session_id}
                if any(name not in online for name in requested):
                    return {"success": False, "output": "Name other online players to bring with you."}
                companions_by_session = {online[name]: self._session_players[online[name]] for name in requested}
                records = {record.id: record for record in await session.scalars(select(PlayerRecord)
                    .where(PlayerRecord.id.in_(companions_by_session.values())).order_by(PlayerRecord.id)
                    .with_for_update())}
                for sid, companion_id in companions_by_session.items():
                    companion = records.get(companion_id)
                    if companion is None or companion.current_room_id != player.current_room_id:
                        return {"success": False, "output": "Everyone must be in your room to teleport together."}
                    if companion.state_data.get("occupied_item"):
                        return {"success": False, "output": f"{companion.username} must leave the item they occupy first."}
                    companions.append((sid, companion))
            await world.lock_world()
            matches = await self._teleport_room_matches(session, destination)
            if not matches:
                return {"success": False, "output": "No room matches that name or ID."}
            if len(matches) > 1:
                return {"success": False, "output": "Multiple rooms share that name. Use a room ID."}
            room_id, room_name = matches[0]
            if self._session_players.get(session_id) != player_id or (
                authorization_check is not None and not await authorization_check()
            ):
                return {"success": False, "output": "Session expired. Please sign in again."}
            repository = GameRepository(session)
            for traveler in [player, *(companion for _, companion in companions)]:
                traveler.current_room_id = room_id
                await repository.discover_room(traveler.id, room_id)
            if not companions:
                return {"success": True, "output": f"You teleport to {room_name}."}
            names = ", ".join(companion.username for _, companion in companions)
            return {
                "success": True,
                "output": f"You teleport to {room_name} with {names}.",
                "events": [{"session_id": sid, "text": f"{player.username} teleports you to {room_name}."}
                           for sid, _ in companions],
            }

    @staticmethod
    async def _teleport_room_matches(session: AsyncSession, destination: str) -> list[tuple[str, str]]:
        columns = select(RoomRecord.id, RoomRecord.name)
        number = parse_room_number(destination)
        if number is not None:
            room = (await session.execute(columns.where(RoomRecord.number == number))).one_or_none()
            return [(room.id, room.name)] if room is not None else []
        exact = (await session.execute(columns.where(RoomRecord.id == destination))).one_or_none()
        if exact is not None:
            return [(exact.id, exact.name)]
        normalized = destination.casefold()
        return [(room_id, name) for room_id, name in await session.execute(columns)
                if name.casefold() == normalized]

    async def _execute_locked(
        self, session_id: str, player_id: str, command: dict[str, Any], *,
        narrate: bool = False, account_id: str | None = None, orb_preview: bool = False,
    ) -> dict[str, Any]:
        active_sessions = dict(self._session_players)
        active_player_ids = list(active_sessions.values())

        if command.get("action") in {"say", "tell"}:
            return await self._speech_result(
                session_id, player_id, command, active_sessions, active_player_ids
            )

        if command.get("action") == "who":
            return await self._who_result(command, active_player_ids, player_id, account_id)
        if command.get("action") == "whoami":
            if command.get("has_arguments"):
                return {"success": False, "output": "Usage: /whoami"}
            return await self._whoami_result(player_id, account_id)

        lock_items = command.get("action") in ITEM_MUTATIONS or command.get("action") in {
            "take",
            "take_from",
            "put",
            "drop",
            "open",
            "close",
            "use",
            "extinguish",
            "move",
            "give",
            "wipe",
            "unlock",
            "repair",
            "light",
            "read",
            "reveal",
            "interact",
            "rail",
        }
        async with self.session_factory() as session:
            async with session.begin():
                repository = GameRepository(session)
                player_record = await repository.load_player_for_update(player_id)
                if orb_preview and not await session.scalar(select(ItemRecord.id).where(
                    ItemRecord.owner_id == player_id, ItemRecord.template_id.like("teleport_orb_%")
                ).limit(1)):
                    return {}
                world, player = await repository.load_world(player_record, lock_items=lock_items)
                if command.get("action") == "move":
                    command = {**command, "direction": resolve_direction(
                        command.get("direction", ""), player.facing_direction)}
                domain_players: dict[str, Player] = world["players"]  # type: ignore[assignment]
                active_players = await repository.load_players(active_player_ids)
                for record in active_players:
                    domain_players[record.id] = Player(
                        id=record.id,
                        name=record.username,
                        current_room_id=record.current_room_id,
                        inventory=[],
                        facing_direction=record.facing_direction,
                        state=dict(record.state_data),
                    )
                if command.get("action") == "interact":
                    world["discovered_room_ids"] = await repository.discovered_room_ids(player_id)
                    account = await session.get(AccountRecord, account_id) if account_id else None
                    world["orb_now"] = datetime.now(timezone.utc)
                    world["orb_cooldown_exempt"] = bool(
                        account and account.player_id == player_id and (account.is_god or account.is_admin)
                    )
                source = player.current_room_id
                if command.get("_orb_source", source) != source:
                    return {"success": False, "output": "The orb settles without moving you."}
                result: dict[str, Any] = execute_command(command, player, world)
                if "_orb_source" in command and "_orb_activation" not in result and result["success"]:
                    return {"success": False, "output": "The orb settles without moving you."}
                if result.get('success') and lock_items:
                    from app.domain.item_dependencies import validate_world_dependencies
                    try:
                        known_holders: dict[str, str] = world.get('_player_rooms', {})  # type: ignore[assignment]
                        holder_rooms = {**known_holders, player.id: player.current_room_id}
                        validate_world_dependencies(world['items'], world['rooms'], holder_rooms)
                    except ValueError:
                        result = {'success': False, 'output': 'That would leave a required lock or key inaccessible. No changes were made.'}
                        world, player = await repository.load_world(player_record)
                if orb_preview:
                    return {**result, "_orb_source": source}
                door_rooms = result.pop('_door_rooms', None)
                door_notice = result.pop('_door_notice', None)
                if door_rooms:
                    result['events'] = [{'session_id': sid, 'text': door_notice}
                        for sid, pid in active_sessions.items() if sid != session_id
                        and any(record.id == pid and record.current_room_id in door_rooms for record in active_players)]
                if narrate and command.get("action") in NARRATED_ACTIONS:
                    try:
                        result["_narration_request"] = NarrationRequest.model_validate({
                            "action": command["action"],
                            "success": result["success"],
                            "authoritative_text": result["output"],
                        })
                    except ValidationError:
                        pass  # An oversized outcome still works without narration.
                if command.get("action") in {"look", "move"} and result.get("success"):
                    npc_names = await NPCRepository(session).visible_names(player.current_room_id)
                    if npc_names:
                        result["output"] += (
                            f"\nNPCs here: {', '.join(npc_names)}. "
                            "Use talk <npc> <message> for a private conversation."
                        )
                    others = sorted(
                        candidate.name
                        for candidate in domain_players.values()
                        if candidate.id != player.id
                        and candidate.current_room_id == player.current_room_id
                    )
                    if others:
                        result["output"] += f"\nAlso here: {', '.join(others)}."
                recipient_id = result.pop("recipient_id", None)
                recipient_output = result.pop("recipient_output", None)
                if recipient_id and recipient_output:
                    recipient_session = next(
                        (
                            candidate_session
                            for candidate_session, candidate_id in active_sessions.items()
                            if candidate_id == recipient_id
                        ),
                        None,
                    )
                    if recipient_session:
                        result["events"] = [
                            {"session_id": recipient_session, "text": recipient_output}
                        ]
                if result.get("success") and not door_rooms:
                    activity_events = self._activity_events(
                        session_id,
                        command,
                        player,
                        active_players,
                        active_sessions,
                    )
                    if activity_events:
                        result.setdefault("events", []).extend(activity_events)
                if lock_items:
                    history = list(player.state.get('item_action_history', []))
                    history.append({'event': 'on_' + str(command.get('action')),
                                    'target': command.get('target'), 'accepted': bool(result.get('success')),
                                    'reason': result.get('output', '')[:1000]})
                    player.state['item_action_history'] = history[-10:]
                await repository.persist_world(
                    world,
                    player,
                    player_record,
                    persist_items=lock_items and result.get('success', False),
                )
                return result

    async def _whoami_result(self, player_id: str, account_id: str | None) -> dict[str, Any]:
        async with self.session_factory() as session:
            repository = GameRepository(session)
            record = await session.get(PlayerRecord, player_id)
            if record is None:
                return {"success": False, "output": "Your character is unavailable."}
            world, player = await repository.load_world(record)
            account = await session.get(AccountRecord, account_id) if account_id else None
            roles = account_roles(account) if account and account.player_id == player_id else []
            rooms: dict[str, Room] = world["rooms"]  # type: ignore[assignment]
            room = rooms[player.current_room_id]
            health = player.state.get("health", DEFAULT_HEALTH)
            maximum_health = player.state.get("maximum_health", DEFAULT_HEALTH)
            capacity = player.state.get("carrying_capacity_kg", DEFAULT_CARRYING_CAPACITY_KG)
            weight = carried_weight(player, world)
        return {"success": True, "output": "\n".join((
            f"Character: {player.name}",
            f"Roles: {', '.join(role.title() for role in roles) if roles else 'Player'}",
            f"Room: {room.name} (#{room.number})",
            f"Facing: {player.facing_direction}",
            f"Health: {health}/{maximum_health}",
            f"Carried weight: {weight:.2f}/{capacity:g} kg",
        ))}

    async def _who_result(
        self, command: dict[str, Any], active_player_ids: list[str],
        viewer_player_id: str, viewer_account_id: str | None,
    ) -> dict[str, Any]:
        raw_page = command.get("page")
        try:
            page = int(raw_page) if raw_page is not None else 1
        except (TypeError, ValueError):
            return {"success": False, "output": "Usage: /who [page]."}
        if page < 1:
            return {"success": False, "output": "Page number must be at least 1."}

        async with self.session_factory() as session:
            repository = GameRepository(session)
            records = await repository.load_players(active_player_ids)
            records.sort(key=lambda record: record.username.casefold())
            page_size = 25
            page_count = max(1, (len(records) + page_size - 1) // page_size)
            if page > page_count:
                return {
                    "success": False,
                    "output": f"There are only {page_count} pages of connected players.",
                }
            start = (page - 1) * page_size
            visible_records = records[start : start + page_size]
            room_names = await repository.room_names({record.current_room_id for record in visible_records})
            account_player_ids = {record.id for record in visible_records}
            account_player_ids.add(viewer_player_id)
            accounts = {account.player_id: account for account in await session.scalars(
                select(AccountRecord).where(AccountRecord.player_id.in_(account_player_ids))
            )}

        viewer = accounts.get(viewer_player_id)
        if viewer is not None and viewer.id != viewer_account_id:
            viewer = None
        can_see_staff = viewer is not None and (viewer.is_god or viewer.can_create)

        heading = f"Players online ({len(records)})"
        if page_count > 1:
            heading += f" — page {page}/{page_count}"
        lines = [f"{heading}:"]
        for record in visible_records:
            account = accounts.get(record.id)
            labels: list[str] = []
            if account is not None:
                if account.is_god and viewer is account:
                    labels.append("God")
                if can_see_staff:
                    if account.is_admin and not account.is_god:
                        labels.append("Admin")
                    if account.is_creator:
                        labels.append("Creator")
                if account.is_moderator:
                    labels.append("Moderator")
            name = f"{record.username} ({', '.join(labels)})" if labels else record.username
            lines.append(f"- {name} — {room_names[record.current_room_id]}")
        return {"success": True, "output": "\n".join(lines)}

    @staticmethod
    def _activity_events(
        session_id: str,
        command: dict[str, Any],
        player: Player,
        active_players: list[Any],
        active_sessions: dict[str, str],
    ) -> list[dict[str, str]]:
        action_value = command.get("action")
        action = action_value if isinstance(action_value, str) else ""
        sender_before = next(record for record in active_players if record.id == player.id)
        sessions_by_player = {
            player_id: candidate_session for candidate_session, player_id in active_sessions.items()
        }
        events: list[dict[str, str]] = []

        if action == "rail" and sender_before.current_room_id != player.current_room_id:
            return [
                {"session_id": sessions_by_player[record.id],
                 "text": f"{player.name} {'arrives' if record.current_room_id == player.current_room_id else 'leaves'} with a minecart."}
                for record in active_players
                if record.id != player.id and record.id in sessions_by_player
                and record.current_room_id in {sender_before.current_room_id, player.current_room_id}
            ]
        if action == "move":
            direction_value = command.get("direction")
            direction = direction_value if isinstance(direction_value, str) else ""
            opposite = {
                "north": "south",
                "south": "north",
                "east": "west",
                "west": "east",
                "up": "below",
                "down": "above",
            }.get(direction, direction)
            for record in active_players:
                recipient_session = sessions_by_player.get(record.id)
                if recipient_session is None or recipient_session == session_id:
                    continue
                if record.current_room_id == sender_before.current_room_id:
                    events.append(
                        {
                            "session_id": recipient_session,
                            "text": f"{player.name} leaves to the {direction}.",
                        }
                    )
                elif record.current_room_id == player.current_room_id:
                    events.append(
                        {
                            "session_id": recipient_session,
                            "text": f"{player.name} arrives from the {opposite}.",
                        }
                    )
            return events

        target = command.get("target")
        activity = {
            "take": f"{player.name} picks up the {target}.",
            "drop": f"{player.name} drops the {target}.",
            "open": f"{player.name} opens the {target}.",
            "close": f"{player.name} closes the {target}.",
            "put": f"{player.name} puts the {target} into a container.",
            "take_from": f"{player.name} takes the {target} from a container.",
            "give": f"{player.name} gives the {target} to another player.",
        }.get(action)
        if activity is None:
            return events

        direct_recipient_name = (
            (command.get("target_player") or "").casefold() if action == "give" else None
        )
        for record in active_players:
            recipient_session = sessions_by_player.get(record.id)
            if (
                recipient_session is not None
                and recipient_session != session_id
                and record.username.casefold() != direct_recipient_name
                and record.current_room_id == player.current_room_id
            ):
                events.append({"session_id": recipient_session, "text": activity})
        return events

    async def _speech_result(
        self,
        session_id: str,
        player_id: str,
        command: dict[str, Any],
        active_sessions: dict[str, str],
        active_player_ids: list[str],
    ) -> dict[str, Any]:
        message = command.get("message")
        if not message:
            usage = (
                "Usage: say to <player> <message>."
                if command.get("action") == "tell"
                else "Say what?"
            )
            return {"success": False, "output": usage}

        async with self.session_factory() as session:
            repository = GameRepository(session)
            records = await repository.load_players(active_player_ids)
        players = {record.id: record for record in records}
        sender = players[player_id]

        if command.get("action") == "tell":
            target_name = command.get("target_player")
            if (target_name or "").casefold() == self._session_usernames[session_id]:
                return {
                    "success": False,
                    "output": choice(SELF_TALK_RESPONSES),
                }
            recipient_session = next(
                (
                    candidate_session
                    for candidate_session, normalized in self._session_usernames.items()
                    if normalized == (target_name or "").casefold()
                ),
                None,
            )
            if recipient_session is None:
                return {
                    "success": False,
                    "output": f"{target_name or 'That player'} is not connected.",
                }
            recipient = players[active_sessions[recipient_session]]
            return {
                "success": True,
                "output": f'You tell {recipient.username}, "{message}"',
                "events": [
                    {
                        "session_id": recipient_session,
                        "text": f'{sender.username} tells you, "{message}"',
                    }
                ],
            }

        events = [
            {"session_id": candidate_session, "text": f'{sender.username} says, "{message}"'}
            for candidate_session, candidate_id in active_sessions.items()
            if candidate_session != session_id
            and players[candidate_id].current_room_id == sender.current_room_id
        ]
        return {
            "success": True,
            "output": f'You say, "{message}"',
            "events": events,
        }

    async def inventory_for_player(self, player_id: str) -> list[str]:
        async with self.session_factory() as session:
            return await GameRepository(session).inventory_for_player(player_id)

    async def client_state(self, session_id: str) -> ClientState:
        player_id = self._session_players[session_id]
        async with self.session_factory() as session:
            return await GameRepository(session).client_state(player_id)

    async def room_for_player(self, player_id: str) -> Room:
        async with self.session_factory() as session:
            return await GameRepository(session).room_for_player(player_id)
