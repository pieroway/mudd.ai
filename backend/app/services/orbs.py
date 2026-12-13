"""Role-checked grants and transfers for teleport orbs."""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.catalogue import CATALOGUE
from app.domain.item import Item
from app.engine.item_rules import carry_error
from app.models import AccountRecord, ItemRecord, PlayerRecord
from app.repositories.game import GameRepository


def _rank(account: AccountRecord) -> int:
    return next((rank for rank, assigned in enumerate(
        (account.is_god, account.is_admin, account.is_creator, account.is_moderator)
    ) if assigned), 4)


async def distribute_orbs(
    factory: async_sessionmaker[AsyncSession], account_id: str | None, player_id: str,
    arguments: list[str], authorized: Callable[[], Awaitable[bool]],
) -> dict[str, Any]:
    def failure(message: str) -> dict[str, Any]:
        return {"success": False, "output": message}

    usage = 'Usage: /orb grant|give <player> <level 1–100> <count>. Quote names that contain spaces.'
    if len(arguments) != 4 or arguments[0].casefold() not in {"grant", "give"}:
        return failure(usage)
    verb, username, raw_level, raw_count = arguments
    if not all(value.isascii() and value.isdecimal() for value in (raw_level, raw_count)):
        return failure(usage)
    level, count = int(raw_level), int(raw_count)
    if not 1 <= level <= 100 or count < 1:
        return failure(usage)
    if account_id is None or not await authorized():
        return failure("Sign in to distribute orbs.")
    grant = verb.casefold() == "grant"
    template = CATALOGUE[f"teleport_orb_{level}"]
    normalized = username.strip().casefold()
    async with factory() as session, session.begin():
        accounts = list(await session.scalars(select(AccountRecord).where(or_(
            AccountRecord.id == account_id, AccountRecord.normalized_username == normalized,
        )).order_by(AccountRecord.id).with_for_update()))
        sender = next((account for account in accounts if account.id == account_id), None)
        if sender is None or sender.player_id != player_id or (grant and not sender.is_god):
            return failure("Only God can grant new teleport orbs." if grant else "Sign in to give orbs.")
        recipient = next((account for account in accounts if account.normalized_username == normalized), None)
        if recipient is None or (grant and _rank(recipient) != 1) or _rank(sender) >= _rank(recipient):
            return failure("Grant new orbs to an admin." if grant else "Give orbs to a player with a lower role.")
        players = {record.id: record for record in await session.scalars(select(PlayerRecord).where(
            PlayerRecord.id.in_((player_id, recipient.player_id))
        ).order_by(PlayerRecord.id).with_for_update())}
        receiver = players[recipient.player_id]
        world, receiving_player = await GameRepository(session).load_world(receiver, lock_items=True)
        items: dict[str, Item] = world["items"]  # type: ignore[assignment]
        if grant:
            transfers = []
            for _ in range(count):
                orb = Item.from_template(str(uuid4()), template, room_id=receiver.current_room_id)
                if carry_error(orb, receiving_player, world):
                    return failure("The recipient cannot carry that many orbs.")
                orb.take_by(receiver.id)
                items[orb.id] = orb
                transfers.append(orb)
        else:
            transfers = [item for item in items.values() if item.owned_by == player_id
                         and item.template_id == template.template_id
                         and not item.relationships.get("attached_to")
                         and not any(other.relationships.get("attached_to") == item.id
                                     for other in items.values())][:count]
            if len(transfers) != count:
                return failure(f"You need {count} carried level {level} teleport orbs to give.")
            for orb in transfers:
                if carry_error(orb, receiving_player, world):
                    return failure("The recipient cannot carry that many orbs.")
                orb.take_by(receiver.id)
        if not await authorized():
            return failure("Your session is no longer active.")
        if grant:
            session.add_all([ItemRecord(
                id=orb.id, name=orb.name, description=orb.description, owner_id=receiver.id,
                template_id=template.template_id, can_use=True, portable=True,
                state_data=orb.state, condition=orb.condition, provenance={"source": "orb_grant"},
            ) for orb in transfers])
        else:
            records = await session.scalars(select(ItemRecord).where(
                ItemRecord.id.in_([orb.id for orb in transfers])
            ))
            by_id = {orb.id: orb for orb in transfers}
            for record in records:
                record.owner_id = receiver.id
                record.relationships = by_id[record.id].relationships
                record.discovery = by_id[record.id].discovery
        orbs = f"{count} level {level} teleport {'orb' if count == 1 else 'orbs'}"
        return {"success": True, "output": f"You give {receiver.username} {orbs}.",
                "_orb_recipient": receiver.id,
                "_orb_notice": f"{players[player_id].username} gives you {orbs}."}
