"""Add claimed_by to invites for guest identity binding

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "invites",
        sa.Column("claimed_by", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_invites_claimed_by_users",
        "invites",
        "users",
        ["claimed_by"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_invites_claimed_by_users", "invites", type_="foreignkey")
    op.drop_column("invites", "claimed_by")
