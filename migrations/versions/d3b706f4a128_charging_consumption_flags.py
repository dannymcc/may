"""Add opt-in partial/missed charge annotations without rewriting history."""
from alembic import op
import sqlalchemy as sa

revision = 'd3b706f4a128'
down_revision = 'c8f301b6a925'
branch_labels = None
depends_on = None


def upgrade():
    columns = {column['name'] for column in sa.inspect(op.get_bind()).get_columns('charging_sessions')}
    for name in ('is_partial', 'is_missed'):
        if name not in columns:
            op.add_column('charging_sessions', sa.Column(name, sa.Boolean(), nullable=False,
                                                        server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('charging_sessions') as batch:
        batch.drop_column('is_missed')
        batch.drop_column('is_partial')
