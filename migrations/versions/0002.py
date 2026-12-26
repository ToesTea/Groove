"""Persist recording metadata separately from owner-managed vinyl pressings."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    c = sa.Column
    op.create_table(
        "recording_metadata",
        c("artist", sa.String, primary_key=True),
        c("title", sa.String, primary_key=True),
        c("album", sa.String, primary_key=True),
        c("fields", sa.JSON, nullable=False),
        c("attempts", sa.Integer, nullable=False),
        c("retry_at", sa.Float, nullable=False),
    )


def downgrade():
    op.drop_table("recording_metadata")
