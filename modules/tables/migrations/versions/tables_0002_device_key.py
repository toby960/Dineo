"""tables: remember which browser a session device belongs to

A guest browser sends a random device key when it scans the QR code. Only its SHA-256
hash is stored, so a repeated (or concurrent) scan from the same browser rejoins as the
same device instead of counting as a second phone.

Revision ID: tables_0002
Revises: tables_0001
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "tables_0002"
down_revision = "tables_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tables_session_devices", sa.Column("device_key_hash", sa.String(64), nullable=True))
    op.create_index(
        "ix_tables_session_devices_session_id_device_key_hash",
        "tables_session_devices",
        ["session_id", "device_key_hash"],
    )


def downgrade() -> None:
    op.drop_index("ix_tables_session_devices_session_id_device_key_hash", table_name="tables_session_devices")
    op.drop_column("tables_session_devices", "device_key_hash")
