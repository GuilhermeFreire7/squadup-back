"""add users.is_banned and the REJECTED participation status

Revision ID: 9c1e4b7a2d10
Revises: 052fdc2388be
Create Date: 2026-12-02 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c1e4b7a2d10"
down_revision: str | Sequence[str] | None = "052fdc2388be"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "users",
        sa.Column("is_banned", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # No PostgreSQL o status é um ENUM nativo (os valores gravados são os nomes, em maiúsculas).
    # No SQLite o Enum vira VARCHAR sem restrição, então não há o que alterar.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TYPE participationstatus ADD VALUE IF NOT EXISTS 'REJECTED'")


def downgrade() -> None:
    """Downgrade schema.

    O PostgreSQL não remove valores de um ENUM. As recusas viram cancelamentos e o valor
    REJECTED fica no tipo, sem uso.
    """
    op.execute("UPDATE participants SET status = 'CANCELLED' WHERE status = 'REJECTED'")
    op.drop_column("users", "is_banned")
