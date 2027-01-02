"""Keep one response per question and separately linked work."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0114_team_responses"
down_revision = "0113_team_questions"
branch_labels = None
depends_on = None

_TABLES = ("team_responses", "team_tasks", "team_work_permissions", "team_response_claims")
_HISTORY = ("teams", "team_stays", "team_question_periods", "team_questions", "team_question_claims")


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["users", "team_policy", *_HISTORY, *_TABLES])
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
            sa.Column("can_create", sa.Boolean(create_constraint=True, name="work_create_flag"), nullable=False),
            sa.Column("can_read", sa.Boolean(create_constraint=True, name="work_read_flag"), nullable=False),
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
    from deerflow.persistence.teams import installation_policy

    db, inspector = _start()
    present = [t for t in _TABLES if inspector.has_table(t)]
    for table in present:
        if db.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Cannot discard responses or team work")
    rows = db.execute(sa.text("SELECT id,version,revision,rules,digest FROM team_policy LIMIT 2")).all()
    try:
        if len(rows) != 1 or rows[0].id != 1:
            raise PolicyError
        active = rows[0]
        if type(active.revision) is not int or active.revision < 1:
            raise PolicyError
        parsed = parse(active.rules)
        if parsed.version != active.version or parsed.digest != active.digest:
            raise PolicyError
        if active.version != 1:
            # Metadata initializes a new database with the newer defaults.
            # Only an untouched installation can return to the original seed.
            if active.version not in (2, 3):
                raise PolicyError
            initial = installation_policy(version=active.version)
            if tuple(active) != (1, initial.version, 1, initial.text, initial.digest):
                raise PolicyError
            for table in _HISTORY:
                if db.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
                    raise PolicyError
            original = installation_policy()
            db.execute(sa.text("UPDATE team_policy SET version=1,rules=:rules,digest=:digest WHERE id=1"), {"rules": original.text, "digest": original.digest})
    except PolicyError:
        raise RuntimeError("Restore a reviewed format 1 team policy before downgrade") from None
    for table in present:
        op.drop_table(table)
