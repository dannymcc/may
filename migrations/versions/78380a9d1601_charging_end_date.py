"""Preserve charging end dates for overnight and multiday sessions (#380)."""
from alembic import op
import sqlalchemy as sa

revision = '78380a9d1601'
down_revision = 'd25d8b000957'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if 'charging_sessions' in inspector.get_table_names() and 'end_date' not in {
            column['name'] for column in inspector.get_columns('charging_sessions')}:
        with op.batch_alter_table('charging_sessions') as batch:
            batch.add_column(sa.Column('end_date', sa.Date(), nullable=True))


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if 'charging_sessions' in inspector.get_table_names() and 'end_date' in {
            column['name'] for column in inspector.get_columns('charging_sessions')}:
        with op.batch_alter_table('charging_sessions') as batch:
            batch.drop_column('end_date')
