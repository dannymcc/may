"""Keep deleted note and reminder IDs from being reused on SQLite."""
from alembic import op
import sqlalchemy as sa

revision = '91ec486a0001'
down_revision = '78380a9d1601'
branch_labels = None
depends_on = None


def _rebuild(autoincrement):
    bind = op.get_bind()
    if bind.dialect.name != 'sqlite':
        return
    for table in ('notes', 'reminders'):
        ddl = bind.execute(sa.text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=:name"
        ), {'name': table}).scalar()
        if ddl and ('AUTOINCREMENT' in ddl.upper()) != autoincrement:
            with op.batch_alter_table(
                table, recreate='always',
                table_kwargs={'sqlite_autoincrement': autoincrement}
            ):
                pass


def upgrade():
    _rebuild(True)


def downgrade():
    _rebuild(False)
