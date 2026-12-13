from datetime import datetime, timedelta, timezone

from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db import engine
from app.db.seed import seed_world
from app.domain.catalogue import CATALOGUE
from app.domain.item import Item
from app.domain.orb import orb_color, orb_cooldown, start_orb_cooldown
from app.models import ExitRecord, ItemRecord, ItemTemplateRecord, RoomRecord
from app.models.game import DoorRecord
from app.services.auth import register_account
from app.services.game import GameService
from app.services.roles import bootstrap_god, change_role
from tests.test_services.test_world_generation import command, connect


async def test_regular_player_can_pick_up_an_existing_dropped_orb_after_startup(session_factory):
    async with session_factory() as session, session.begin():
        template = await session.get(ItemTemplateRecord, "teleport_orb_40")
        assert template is not None
        template.capabilities = {"usable": {}, "teleport": {"level": 40}}
        session.add(ItemRecord(
            id="dropped-orb", name="level 40 teleport orb", description="A crystal orb.",
            template_id=template.id, room_id="town_square", portable=True, can_use=True,
        ))
        await session.flush()
        await seed_world(session)

    player = await register_account("Orb Finder", "Password1!")
    game = GameService(session_factory)
    await game.connect_player("finder", player.username, player_id=player.player_id)
    for verb in ("take", "drop", "take"):
        result = await game.execute(
            "finder", f"{verb} level 40 teleport orb", account_id=player.account_id,
        )
        assert result["success"], result["output"]
    assert (await game.client_state("finder")).inventory[0].id == "dropped-orb"
    help_result = await game.execute("finder", "help", account_id=player.account_id)
    assert "use level 40 teleport orb on Town Square" in help_result["output"]
    use = await game.execute("finder", "use level 40 teleport orb", account_id=player.account_id)
    assert not use["success"]
    assert use["output"] == "Use: use level 40 teleport orb on <room name or #number>"


async def test_orbs_use_walkable_range_and_respect_room_restrictions(session_factory, monkeypatch):
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    class Clock:
        @staticmethod
        def now(_timezone):
            return now

    monkeypatch.setattr("app.services.game.datetime", Clock)
    async with session_factory() as session, session.begin():
        session.add_all([
            RoomRecord(id=room_id, name=name, description="A test room.")
            for room_id, name in [
                ("orb_landing", "Orb Landing"), ("orb_loft", "Orb Loft"),
                ("orb_roof", "Orb Roof"), ("orb_vault", "Orb Vault"),
            ]
        ])
        await session.flush()
        session.add(DoorRecord(id="orb_door", name="stair door", description="A stair door.",
                               room_id="town_square", destination_room_id="orb_landing", is_open=True))
        await session.flush()
        for source, destination in [
            ("town_square", "orb_landing"), ("orb_landing", "orb_loft"), ("orb_loft", "orb_roof"),
        ]:
            door_id = "orb_door" if source == "town_square" else None
            session.add_all([
                ExitRecord(room_id=source, direction="up", destination_room_id=destination, door_id=door_id),
                ExitRecord(room_id=destination, direction="down", destination_room_id=source, door_id=door_id),
            ])
        session.add_all([
            ItemRecord(id=f"test_orb_{level}", name=f"level {level} teleport orb", description="A crystal orb.",
                       room_id="town_square", template_id=f"teleport_orb_{level}", can_use=True)
            for level in (1, 100)
        ])

    game, _, builder = await connect(session_factory)
    assert (await command(game, builder, "/teleport town_square"))["success"]
    assert not (await command(game, builder, "/item spawn teleport_orb_1"))["success"]
    player = await register_account("Orb User", "Password1!")
    await game.connect_player("orb-user", player.username, player_id=player.player_id)

    async def play(text):
        return await game.execute("orb-user", text, account_id=player.account_id)

    assert not (await play("use level 1 teleport orb on Orb Loft"))["success"]
    for level in (1, 100):
        assert (await play(f"take level {level} teleport orb"))["success"]
    assert not (await play("use level 1 teleport orb on Orb Loft"))["success"]

    for direction in ("up", "up", "up", "down", "down", "down"):
        assert (await play(direction))["success"]
    assert not (await play("use level 1 teleport orb on Orb Roof"))["success"]
    async def announce(text):
        assert "pulse quickens" in text
        assert (await game.client_state("orb-user")).room_id == "town_square"
        return True

    result = await game.execute("orb-user", "use level 1 teleport orb on Orb Loft",
                                account_id=player.account_id, announce_orb=announce)
    assert result["success"] and "fades to a steady" in result["output"]
    assert (await game.client_state("orb-user")).room_id == "orb_loft"
    assert "60 seconds" in (await play("use level 1 teleport orb on Town Square"))["output"]
    now += timedelta(seconds=60)
    assert (await play("use level 1 teleport orb on Town Square"))["success"]
    assert "120 seconds" in (await play("use level 1 teleport orb on Orb Loft"))["output"]
    now += timedelta(seconds=120)

    async with session_factory() as session, session.begin():
        await session.execute(update(DoorRecord).where(DoorRecord.id == "orb_door").values(is_open=False))
    assert not (await play("use level 1 teleport orb on Orb Loft"))["success"]

    assert (await command(game, builder, "/teleport orb_vault"))["success"]
    builder_map = (await game.client_state("admin")).map
    assert len({room.number for room in builder_map.rooms}) == len(builder_map.rooms)
    vault_number = next(room.number for room in builder_map.rooms if room.id == "orb_vault")
    assert (await command(game, builder, "/world restrict-teleport on"))["success"]
    restricted = await play("use level 100 teleport orb on Orb Vault")
    missing = await play("use level 100 teleport orb on Missing Room")
    assert not restricted["success"] and restricted["output"] == missing["output"]
    restricted_by_number = await play(f"use level 100 teleport orb on #{vault_number}")
    assert not restricted_by_number["success"] and restricted_by_number["output"] == missing["output"]
    assert (await game.client_state("orb-user")).room_id == "town_square"
    assert not (await play("/world restrict-teleport off"))["success"]

    assert (await command(game, builder, "/world restrict-teleport off"))["success"]
    assert (await command(game, builder, "/world rename The Old Orb Vault"))["success"]
    assert (await command(game, builder, "/teleport town_square"))["success"]
    assert (await command(game, builder, f"/teleport #{vault_number}"))["success"]
    assert (await play(f"use level 100 teleport orb on #{vault_number}"))["success"]
    state = await game.client_state("orb-user")
    assert state.room_id == "orb_vault"
    vault = next(room for room in state.map.rooms if room.id == "orb_vault")
    assert (vault.name, vault.number) == ("The Old Orb Vault", vault_number)
    assert len([item for item in state.inventory if "teleport orb" in item.name]) == 2


def test_orb_cooldown_resets_after_a_full_idle_day_and_levels_have_distinct_colors():
    orb = Item.from_template("orb", CATALOGUE["teleport_orb_100"], owned_by="player")
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    assert orb_cooldown(orb, 100, now) == (0, 5)
    start_orb_cooldown(orb, now, 5)
    assert orb_cooldown(orb, 100, now + timedelta(days=1)) == (0, 10)
    assert orb_cooldown(orb, 100, now + timedelta(days=1, seconds=5)) == (0, 5)
    assert len({orb_color(level) for level in range(1, 101)}) == 100


async def test_god_grants_and_roles_transfer_only_existing_stock_downward():
    god = await register_account("Alan", "Password1!")
    admin = await register_account("Rob", "Password1!")
    creator = await register_account("World Creator", "Password1!")
    player = await register_account("Regular", "Password1!")
    async with engine.connect() as connection, connection.begin() as transaction:
        factory = async_sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        await bootstrap_god(factory)
        await change_role(factory, god.account_id, admin.username, "admin", True)
        await change_role(factory, admin.account_id, creator.username, "creator", True)
        game = GameService(factory)
        for identity in (god, admin, creator, player):
            await game.connect_player(identity.username, identity.username, player_id=identity.player_id)

        async def play(identity, text):
            return await game.execute(identity.username, text, account_id=identity.account_id)

        assert not (await play(admin, '/orb grant "World Creator" 50 10'))["success"]
        assert not (await play(god, '/orb grant "World Creator" 50 10'))["success"]
        assert (await play(god, "/orb grant Rob 50 10"))["success"]
        assert len((await game.client_state("Rob")).inventory) == 10
        assert (await play(admin, 'use level 50 teleport orb on Town Square'))["success"]
        assert (await play(admin, 'use level 50 teleport orb on Town Square'))["success"]
        assert not (await play(admin, '/orb give "World Creator" 50 11'))["success"]
        assert (await play(admin, '/orb give "World Creator" 50 2'))["success"]
        assert not (await play(creator, "/orb give Rob 50 1"))["success"]
        assert (await play(creator, "/orb give Regular 50 1"))["success"]
        assert not (await play(player, "/orb give Rob 50 1"))["success"]
        assert not (await play(player, "give level 50 teleport orb to Rob"))["success"]
        assert (await play(player, "use level 50 teleport orb on Town Square"))["success"]
        assert not (await play(player, "use level 50 teleport orb on Town Square"))["success"]
        assert (await play(player, "drop level 50 teleport orb"))["success"]
        visible = (await game.client_state("World Creator")).visible_objects
        dropped = next(item for item in visible if item.name == "level 50 teleport orb")
        assert dropped.glow_color == orb_color(50)
        assert (await play(creator, f"take {dropped.id}"))["success"]
        assert len((await game.client_state("World Creator")).inventory) == 2
        assert (await play(creator, "use level 50 teleport orb on Town Square"))["success"]
        assert "will be ready" in (await play(creator, "use level 50 teleport orb on Town Square"))["output"]
        await transaction.rollback()
