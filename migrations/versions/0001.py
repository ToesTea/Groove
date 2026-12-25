"""Initial local library and play history."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    c = sa.Column
    op.create_table(
        "records",
        c("id", sa.Integer, primary_key=True),
        c("public", sa.JSON, nullable=False),
        c("private", sa.JSON, nullable=False),
    )
    op.create_table(
        "images", c("id", sa.String, primary_key=True), c("content", sa.LargeBinary, nullable=False)
    )
    op.create_table(
        "settings", c("name", sa.String, primary_key=True), c("value", sa.JSON, nullable=False)
    )
    op.create_table(
        "plays",
        c("id", sa.Integer, primary_key=True),
        c("started", sa.Float, nullable=False),
        c("seconds", sa.Float, nullable=False),
        c("session", sa.String, nullable=False),
        c("record_id", sa.Integer),
        c("track", sa.JSON, nullable=False),
        c("confidence", sa.String, nullable=False),
        c("hidden", sa.Boolean, nullable=False),
        c("sent", sa.Boolean, nullable=False),
    )
    op.create_index("ix_plays_started", "plays", ["started"])
    op.create_index("ix_plays_session", "plays", ["session"])


def downgrade():
    for name in ("plays", "settings", "images", "records"):
        op.drop_table(name)
