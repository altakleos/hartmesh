"""Keep one response per question and separately linked work."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0114_team_responses"
down_revision = "0113_team_questions"
branch_labels = None
depends_on = None

_TABLES = ("team_responses", "team_tasks", "team_work_permissions", "team_response_claims")


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["users", "teams", "team_policy", "team_questions", *_TABLES])
    return db, sa.inspect(db)


def upgrade():
    _, inspector = _start()
    if not inspector.has_table("team_responses"):
        op.create_table(
            "team_responses",
            sa.Column("question_id", sa.String(36), sa.ForeignKey("team_questions.id"), primary_key=True),
            sa.Column("responder", sa.String(36), nullable=False),
            sa.Column("reply", sa.Text),
            sa.Column("first_task", sa.String(36)),
            sa.CheckConstraint("(reply IS NULL) <> (first_task IS NULL)", name="response_kind"),
        )
    if not inspector.has_table("team_tasks"):
        op.create_table(
            "team_tasks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("team_id", sa.String(36), sa.ForeignKey("teams.id"), nullable=False),
            sa.Column("question_id", sa.String(36), sa.ForeignKey("team_questions.id"), nullable=False),
            sa.Column("setter", sa.String(36), nullable=False),
            sa.Column("stay", sa.BigInteger, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("instructions", sa.Text, nullable=False),
            sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("zone", sa.String(128), nullable=False),
            sa.Column("revision", sa.Integer, nullable=False),
            sa.CheckConstraint("created_at < run_at AND revision > 0", name="team_task_terms"),
        )
        op.create_index("ix_team_task_links", "team_tasks", ["team_id", "question_id", "created_at", "id"])
    if not inspector.has_table("team_work_permissions"):
        op.create_table(
            "team_work_permissions",
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("team_id", sa.String(36), sa.ForeignKey("teams.id"), primary_key=True),
            sa.Column("account_created", sa.DateTime(timezone=True), nullable=False),
            sa.Column("stay", sa.BigInteger, nullable=False),
            sa.Column("version", sa.String(32), nullable=False),
            sa.Column("can_create", sa.Boolean, nullable=False),
            sa.Column("can_read", sa.Boolean, nullable=False),
            sa.CheckConstraint("length(version) = 32 AND stay > 0", name="work_permission_version"),
        )
    if not inspector.has_table("team_response_claims"):
        op.create_table(
            "team_response_claims",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("account_created", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("question_id", sa.String(36), sa.ForeignKey("team_questions.id"), nullable=False),
            sa.Column("payload", sa.String(64), nullable=False),
            sa.Column("authority", sa.String(64), nullable=False),
            sa.Column("retry_key", sa.String(128)),
            sa.Column("task_id", sa.String(36)),
            sa.UniqueConstraint("user_id", "retry_key"),
        )
        op.create_index("ix_response_cleanup", "team_response_claims", ["expires_at"], sqlite_where=sa.text("retry_key IS NULL"), postgresql_where=sa.text("retry_key IS NULL"))


def downgrade():
    from deerflow.access.team_policy import PolicyError, parse

    db, inspector = _start()
    present = [t for t in _TABLES if inspector.has_table(t)]
    for table in present:
        if db.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Cannot discard responses or team work")
    active = db.execute(sa.text("SELECT version,revision,rules,digest FROM team_policy WHERE id=1")).first()
    try:
        if not active or active.version != 1 or active.revision < 1:
            raise PolicyError
        parsed = parse(active.rules)
        if parsed.version != 1 or parsed.digest != active.digest:
            raise PolicyError
    except PolicyError:
        raise RuntimeError("Restore a reviewed format 1 team policy before downgrade") from None
    for table in present:
        op.drop_table(table)
