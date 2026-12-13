from sqlalchemy import literal, or_, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ExitRecord, ItemRecord, RoomRecord
from app.world import create_world
from app.domain.npc import EDRIC_ID, EDRIC_ROOM
from app.models.npc import NPCRecord
from app.models.game import BuildingRecord
from app.models import ItemTemplateRecord
from app.domain.catalogue import CATALOGUE


async def seed_world(session: AsyncSession) -> None:
    """Insert the deterministic world without resetting persistent state."""
    world = create_world()
    await session.execute(insert(ItemTemplateRecord).values([
        {'id': template.template_id, 'name': template.name,
         'aliases': list(template.aliases), 'categories': list(template.categories),
         'short_description': template.description.short, 'examine_description': template.description.examine,
         'material': template.material, 'physical': template.physical.model_dump(),
         'capabilities': template.capabilities, 'default_state': template.default_state,
         'value': template.value.model_dump(), 'rarity': template.rarity,
         'equipment_slots': list(template.equipment_slots), 'stackable': template.stackable,
         'attributes': template.attributes} for template in CATALOGUE.values()
    ]).on_conflict_do_nothing(index_elements=['id']))

    # Existing orb templates can predate the pickup and drop capabilities.
    orb_template_ids = [
        template.template_id for template in CATALOGUE.values()
        if "teleport" in template.capabilities
    ]
    capabilities = ItemTemplateRecord.capabilities
    orb_capability_defaults = literal({"takeable": {}, "droppable": {}}, type_=JSONB)
    await session.execute(
        update(ItemTemplateRecord)
        .where(
            ItemTemplateRecord.id.in_(orb_template_ids),
            or_(~capabilities.has_key("takeable"), ~capabilities.has_key("droppable")),
        )
        .values(capabilities=orb_capability_defaults.concat(capabilities))
        .execution_options(synchronize_session=False)
    )

    for building_id, name in [('inn', 'Inn'), ('blacksmith', 'Blacksmith')]:
        if await session.get(BuildingRecord, building_id) is None:
            session.add(BuildingRecord(id=building_id, name=name))
    await session.flush()

    for room in world["rooms"].values():
        if await session.get(RoomRecord, room.id) is None:
            session.add(RoomRecord(id=room.id, name=room.name, description=room.description,
                                   building_id=room.id if room.id in {'inn', 'blacksmith'} else None))
    await session.flush()

    if await session.get(NPCRecord, EDRIC_ID) is None:
        session.add(NPCRecord(
            id=EDRIC_ID, name="Edric", room_id=EDRIC_ROOM,
            secret="Edric keeps an unsent letter to his estranged brother.",
        ))

    for room in world["rooms"].values():
        for direction, destination_room_id in room.exits.items():
            key = {"room_id": room.id, "direction": direction}
            if await session.get(ExitRecord, key) is None:
                session.add(
                    ExitRecord(
                        room_id=room.id,
                        direction=direction,
                        destination_room_id=destination_room_id,
                    )
                )

    for item in world["items"].values():
        record = await session.get(ItemRecord, item.id)
        if record is None:
            session.add(
                ItemRecord(
                    id=item.id,
                    name=item.name,
                    description=item.description,
                    room_id=item.room_id,
                    owner_id=None,
                    container_id=None,
                    can_open=item.can_open,
                    is_open=item.is_open,
                    can_use=item.can_use,
                    use_message=item.use_message,
                    is_light_source=item.is_light_source,
                    is_lit=item.is_lit,
                    fuel_remaining=item.fuel_remaining,
                )
            )
        else:
            # Seeded item prose is canonical, while location, ownership, and
            # consumable state remain persistent player-controlled state.
            record.description = item.description
            record.can_open = item.can_open
            record.can_use = item.can_use
            record.use_message = item.use_message
            record.is_light_source = item.is_light_source
            if record.fuel_remaining is None and item.fuel_remaining is not None:
                record.fuel_remaining = item.fuel_remaining
