"""Assign permanent numeric addresses to existing and future rooms."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE SEQUENCE room_number_seq AS integer")
    op.add_column("rooms", sa.Column(
        "number", sa.Integer(), server_default=sa.text("nextval('room_number_seq')"), nullable=False,
    ))
    op.create_unique_constraint("uq_rooms_number", "rooms", ["number"])
    op.create_check_constraint("ck_rooms_number_positive", "rooms", "number > 0")


def downgrade():
    op.drop_column("rooms", "number")
    op.execute("DROP SEQUENCE room_number_seq")
