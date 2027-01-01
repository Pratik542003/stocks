"""Disambiguate the two unique constraints on existing SQLite watchlist items.

Older SQLite databases accepted duplicate constraint names. PostgreSQL and
new databases already use distinct names from the corrected initial revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "sqlite" or op.get_context().as_sql:
        return
    # Rename before handing the reflected table to Alembic. Otherwise batch
    # mode keeps only one constraint for the shared name when rebuilding.
    items = sa.Table("watchlist_items", sa.MetaData(), autoload_with=connection)
    for constraint in items.constraints:
        if (
            isinstance(constraint, sa.UniqueConstraint)
            and constraint.name == "uq_watchlist_items_watchlist_id"
            and list(constraint.columns.keys()) == ["watchlist_id", "sector_id"]
        ):
            constraint.name = "uq_watchlist_items_watchlist_sector"
            with op.batch_alter_table(items.name, copy_from=items, recreate="always"):
                pass
            break


def downgrade() -> None:
    # The names are compatible with 0007. Keep both uniqueness guarantees.
    pass
