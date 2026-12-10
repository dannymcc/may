"""Link accounts to an OpenID Connect subject."""
from alembic import op
import sqlalchemy as sa

revision = 'b8e1f4a2c6d0'
down_revision = 'a7d4e2c8f913'
branch_labels = None
depends_on = None


def upgrade():
    # The migration CLI may have already started May's schema recovery.
    inspector = sa.inspect(op.get_bind())
    if not any(column['name'] == 'oidc_sub' for column in inspector.get_columns('users')):
        op.add_column('users', sa.Column('oidc_sub', sa.String(255)))
    if not any(index['name'] == 'ix_users_oidc_sub' for index in inspector.get_indexes('users')):
        op.create_index('ix_users_oidc_sub', 'users', ['oidc_sub'], unique=True)


def downgrade():
    op.drop_index('ix_users_oidc_sub', table_name='users')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('oidc_sub')
