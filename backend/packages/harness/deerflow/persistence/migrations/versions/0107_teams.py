"""Store the hierarchy, membership intervals and one installation rule table."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0107_teams"
down_revision = "0106_memory_item_vectors"
branch_labels = None
depends_on = None


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["users", "teams", "team_stays", "team_policy"])
    return db, sa.inspect(db)


def upgrade():
    from deerflow.persistence.teams import installation_policy

    db, inspector = _start()
    if not inspector.has_table("teams"):
        op.create_table(
            "teams",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.Text, nullable=False),
            sa.Column("parent_id", sa.String(36), sa.ForeignKey("teams.id")),
            sa.CheckConstraint("id <> parent_id", name="team_not_parent"),
        )
    if not inspector.has_table("team_stays"):
        op.create_table(
            "team_stays",
            sa.Column("n", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("team_id", sa.String(36), sa.ForeignKey("teams.id"), nullable=False),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(16), nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("left_at", sa.DateTime(timezone=True)),
            sa.CheckConstraint("role IN ('member','manager')", name="team_stay_role"),
        )
        op.create_index("ix_team_stays_user_id", "team_stays", ["user_id"])
        op.create_index("uq_team_current", "team_stays", ["team_id", "user_id"], unique=True, sqlite_where=sa.text("left_at IS NULL"), postgresql_where=sa.text("left_at IS NULL"))
    if not inspector.has_table("team_policy"):
        table = op.create_table(
            "team_policy",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("version", sa.Integer, nullable=False),
            sa.Column("revision", sa.BigInteger, nullable=False),
            sa.Column("rules", sa.Text, nullable=False),
            sa.Column("digest", sa.String(64), nullable=False),
            sa.CheckConstraint("id = 1", name="single_team_policy"),
        )
        initial = installation_policy()
        db.execute(table.insert().values(id=1, version=initial.version, revision=1, rules=initial.text, digest=initial.digest))


def downgrade():
    from deerflow.persistence.teams import installation_policy

    db, inspector = _start()
    if inspector.has_table("team_policy"):
        initial = installation_policy()
        if db.execute(sa.text("SELECT id,version,revision,rules,digest FROM team_policy")).all() != [(1, initial.version, 1, initial.text, initial.digest)]:
            raise RuntimeError("Restore a backup to downgrade after changing the team policy")
    for table in ("team_stays", "teams"):
        if inspector.has_table(table) and db.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Cannot discard teams or membership records")
    for table in ("team_stays", "teams", "team_policy"):
        if inspector.has_table(table):
            op.drop_table(table)
