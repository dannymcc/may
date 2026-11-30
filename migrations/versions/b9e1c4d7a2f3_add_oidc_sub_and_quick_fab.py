"""Link users to an OpenID Connect identity, and add the quick fuel button pref."""
from alembic import op
import sqlalchemy as sa

revision = 'b9e1c4d7a2f3'
down_revision = 'a7d4e2c8f913'
branch_labels = None
depends_on = None


def upgrade():
    # May's startup schema recovery may already have added these.
    bind = op.get_bind()
    columns = {c['name'] for c in sa.inspect(bind).get_columns('users')}
    indexes = {i['name'] for i in sa.inspect(bind).get_indexes('users')}
    if 'oidc_sub' not in columns:
        op.add_column('users', sa.Column('oidc_sub', sa.String(255), nullable=True))
    if 'ix_users_oidc_sub' not in indexes:
        op.create_index('ix_users_oidc_sub', 'users', ['oidc_sub'], unique=True)
    if 'show_quick_fab' not in columns:
        op.add_column('users', sa.Column('show_quick_fab', sa.Boolean(), nullable=False,
                                         server_default=sa.true()))


def downgrade():
    op.drop_index('ix_users_oidc_sub', table_name='users')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('show_quick_fab')
        batch.drop_column('oidc_sub')
