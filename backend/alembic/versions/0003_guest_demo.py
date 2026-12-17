"""Isolate temporary guest data and persist guest quotas."""
import sqlalchemy as sa
from alembic import op

revision = "0003_guest_demo"
down_revision = "0002_seed_plans_trainers"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "demo_ips",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.BigInteger, nullable=False),
        sa.Column("actions", sa.JSON, nullable=False),
        sa.Column("starts", sa.JSON, nullable=False),
        sa.Column("request_minute", sa.BigInteger, nullable=False),
        sa.Column("requests", sa.Integer, nullable=False),
    )
    op.create_index("ix_demo_ips_expires_at", "demo_ips", ["expires_at"])
    op.create_table(
        "demo_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("ip_key", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_demo_sessions_expires_at", "demo_sessions", ["expires_at"])
    op.create_table(
        "demo_members",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("session_key", sa.String(64), sa.ForeignKey("demo_sessions.token_hash", ondelete="CASCADE"), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("gender", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("plan_id", sa.Integer, nullable=False),
        sa.Column("trainer_id", sa.Integer, nullable=True),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_demo_members_session_key", "demo_members", ["session_key"])
    op.create_table(
        "demo_checkins",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("member_id", sa.Integer, sa.ForeignKey("demo_members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_demo_checkins_member_id", "demo_checkins", ["member_id"])


def downgrade():
    for table in ("demo_checkins", "demo_members", "demo_sessions", "demo_ips"):
        op.drop_table(table)
