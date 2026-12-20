"""Add route control closures, proposals, and session settings.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column(
            "auto_accept_host_proposals",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "sessions",
        sa.Column(
            "proposal_seq",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )

    op.create_table(
        "closures",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("edge_ids", sa.JSON(), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("graph_sha", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_closures_session_id", "closures", ["session_id"])
    op.create_index(
        "ix_closures_session_active",
        "closures",
        ["session_id", "removed_at", "expires_at"],
    )
    op.create_index("ix_closures_created_by", "closures", ["created_by"])

    op.create_table(
        "proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.JSON(), nullable=False),
        sa.Column("destination", sa.JSON(), nullable=False),
        sa.Column("via_points", sa.JSON(), nullable=False),
        sa.Column("blocked_edge_ids", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(length=280), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "auto_accepted",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("graph_sha", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','accepted','declined','expired','superseded','withdrawn')",
            name="ck_proposals_status",
        ),
        sa.CheckConstraint("seq > 0", name="ck_proposals_seq_positive"),
        sa.CheckConstraint("char_length(note) <= 280", name="ck_proposals_note_length"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "seq", name="uq_proposals_session_seq"),
    )
    op.create_index("ix_proposals_session_status", "proposals", ["session_id", "status"])
    op.create_index("ix_proposals_created_by", "proposals", ["created_by"])
    op.create_index(
        "uq_proposals_one_pending_per_session",
        "proposals",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.add_column("sessions", sa.Column("active_proposal_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_sessions_active_proposal_id_proposals",
        "sessions",
        "proposals",
        ["active_proposal_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_sessions_active_proposal_id_proposals", "sessions", type_="foreignkey"
    )
    op.drop_column("sessions", "active_proposal_id")
    op.drop_index("uq_proposals_one_pending_per_session", table_name="proposals")
    op.drop_index("ix_proposals_created_by", table_name="proposals")
    op.drop_index("ix_proposals_session_status", table_name="proposals")
    op.drop_table("proposals")
    op.drop_index("ix_closures_created_by", table_name="closures")
    op.drop_index("ix_closures_session_active", table_name="closures")
    op.drop_index("ix_closures_session_id", table_name="closures")
    op.drop_table("closures")
    op.drop_column("sessions", "proposal_seq")
    op.drop_column("sessions", "auto_accept_host_proposals")
