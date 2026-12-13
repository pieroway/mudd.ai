from sqlalchemy import update

from app.models import ExitRecord, RoomRecord
from app.models.game import DoorRecord
from app.services.auth import register_account
from tests.test_services.test_world_generation import command, connect


async def test_orbs_use_walkable_range_and_respect_room_restrictions(session_factory):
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

    game, _, builder = await connect(session_factory)
    assert (await command(game, builder, "/teleport town_square"))["success"]
    for level in (1, 100):
        assert (await command(game, builder, f"/item spawn teleport_orb_{level}"))["success"]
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
    assert (await play("use level 1 teleport orb on Orb Loft"))["success"]
    assert (await game.client_state("orb-user")).room_id == "orb_loft"
    assert (await play("use level 1 teleport orb on Town Square"))["success"]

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
