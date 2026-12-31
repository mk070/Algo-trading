"""Add owner Web Push subscriptions and durable delivery outbox.

Revision ID: 012_web_push
Revises: 011_ai_research_agents
"""
from alembic import op
import sqlalchemy as sa

revision = "012_web_push"
down_revision = "011_ai_research_agents"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("idx_alert_type_ts", "alerts", ["type", "ts"])
    op.create_table(
        "push_devices",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("endpoint", sa.Text, nullable=False),
        sa.Column("p256dh", sa.String(100), nullable=False),
        sa.Column("auth", sa.String(32), nullable=False),
        sa.Column("vapid_key_id", sa.String(64), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "push_deliveries",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("alert_id", sa.Integer, sa.ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.String(64), sa.ForeignKey("push_devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(36), nullable=True),
        sa.Column("last_error", sa.String(32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("alert_id", "device_id", name="uq_push_alert_device"),
    )
    op.create_index("idx_push_delivery_due", "push_deliveries", ["status", "next_attempt_at"])
    op.create_index("idx_push_delivery_device", "push_deliveries", ["device_id"])


def downgrade():
    # Only the new notification records are removed; existing paper records remain.
    op.drop_table("push_deliveries")
    op.drop_table("push_devices")
    op.drop_index("idx_alert_type_ts", table_name="alerts")
