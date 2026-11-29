"""Migration 011: AI Research Agent tables.

Adds (idempotently, safe if Base.metadata.create_all already created tables):
  ai_agent_executions
  ai_research_assessments
  ai_provider_usage

Revision ID: 011_ai_research_agents
Revises: 010_lab_paper_connect
"""
from alembic import op
import sqlalchemy as sa

revision = "011_ai_research_agents"
down_revision = "010_lab_paper_connect"
branch_labels = None
depends_on = None


def _ensure_index(insp: sa.Inspector, table: str, name: str, cols: list[str], unique: bool = False) -> None:
    existing = {idx["name"] for idx in insp.get_indexes(table)}
    if name not in existing:
        op.create_index(name, table, cols, unique=unique)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # ── 1. ai_agent_executions ──────────────────────────────────────────────
    if not insp.has_table("ai_agent_executions"):
        op.create_table(
            "ai_agent_executions",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("agent_name", sa.String(50), nullable=False),
            sa.Column("symbol", sa.String(50), nullable=False),
            sa.Column("market", sa.String(10), nullable=False, server_default="IN"),
            sa.Column("input_hash", sa.String(64), nullable=False),
            sa.Column("provider", sa.String(50), nullable=False),
            sa.Column("model_id", sa.String(100), nullable=False),
            sa.Column("prompt_version", sa.String(20), nullable=False, server_default="1.0"),
            sa.Column("input_record_ids", sa.Text, nullable=True),
            sa.Column("output_json", sa.Text, nullable=True),
            sa.Column("validation_status", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("generated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("latency_sec", sa.Float, nullable=True),
            sa.Column("input_tokens", sa.Integer, nullable=True),
            sa.Column("output_tokens", sa.Integer, nullable=True),
            sa.Column("error_code", sa.String(50), nullable=True),
            sa.Column("is_valid", sa.Boolean, nullable=False, server_default="false"),
        )
    insp = sa.inspect(bind)
    _ensure_index(insp, "ai_agent_executions", "idx_ai_exec_agent_sym", ["agent_name", "symbol"])
    _ensure_index(insp, "ai_agent_executions", "idx_ai_exec_hash", ["input_hash"])
    _ensure_index(insp, "ai_agent_executions", "idx_ai_exec_generated", ["generated_at"])

    # ── 2. ai_research_assessments ──────────────────────────────────────────
    if not insp.has_table("ai_research_assessments"):
        op.create_table(
            "ai_research_assessments",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("symbol", sa.String(50), nullable=False),
            sa.Column("market", sa.String(10), nullable=False, server_default="IN"),
            sa.Column("final_status", sa.String(30), nullable=False),
            sa.Column("summary", sa.Text, nullable=True),
            sa.Column("evidence_json", sa.Text, nullable=True),
            sa.Column("risks_json", sa.Text, nullable=True),
            sa.Column("confidence", sa.Float, nullable=True),
            sa.Column("requires_human_review", sa.Boolean, nullable=False, server_default="false"),
            sa.Column("generated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("agent_execution_id", sa.Integer, sa.ForeignKey("ai_agent_executions.id"), nullable=True),
            sa.Column(
                "superseded_by",
                sa.Integer,
                sa.ForeignKey("ai_research_assessments.id", name="fk_ai_assess_superseded", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    insp = sa.inspect(bind)
    _ensure_index(insp, "ai_research_assessments", "idx_ai_assess_sym_mkt", ["symbol", "market"])
    _ensure_index(insp, "ai_research_assessments", "idx_ai_assess_status", ["final_status"])
    _ensure_index(insp, "ai_research_assessments", "idx_ai_assess_generated", ["generated_at"])

    # ── 3. ai_provider_usage ───────────────────────────────────────────────
    if not insp.has_table("ai_provider_usage"):
        op.create_table(
            "ai_provider_usage",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("date", sa.Date, nullable=False),
            sa.Column("provider", sa.String(50), nullable=False),
            sa.Column("model_id", sa.String(100), nullable=False),
            sa.Column("reserved_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("request_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("failed_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("total_input_tokens", sa.Integer, nullable=False, server_default="0"),
            sa.Column("total_output_tokens", sa.Integer, nullable=False, server_default="0"),
            sa.Column("quota_exhausted_at", sa.DateTime(timezone=True), nullable=True),
        )
    else:
        cols = {c["name"] for c in insp.get_columns("ai_provider_usage")}
        if "reserved_count" not in cols:
            op.add_column("ai_provider_usage", sa.Column("reserved_count", sa.Integer, nullable=False, server_default="0"))
        if "failed_count" not in cols:
            op.add_column("ai_provider_usage", sa.Column("failed_count", sa.Integer, nullable=False, server_default="0"))
    insp = sa.inspect(bind)
    _ensure_index(insp, "ai_provider_usage", "idx_ai_usage_date_provider", ["date", "provider"])
    _ensure_index(insp, "ai_provider_usage", "uq_ai_usage_date_prov_model", ["date", "provider", "model_id"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table("ai_provider_usage"):
        op.drop_table("ai_provider_usage")

    if insp.has_table("ai_research_assessments"):
        op.drop_table("ai_research_assessments")

    if insp.has_table("ai_agent_executions"):
        op.drop_table("ai_agent_executions")
