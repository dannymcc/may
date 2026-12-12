"""Add optional garages and standalone readings without changing existing records."""
from alembic import op
import sqlalchemy as sa

revision = 'c8f301b6a925'
down_revision = 'b8e1f4a2c6d0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if 'garages' not in tables:
        op.create_table('garages', sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('identity', sa.String(36), nullable=False, unique=True),
            sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('name', sa.String(100), nullable=False), sa.Column('created_at', sa.DateTime()))
    if 'garage_members' not in tables:
        op.create_table('garage_members',
            sa.Column('garage_id', sa.Integer(), sa.ForeignKey('garages.id'), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), primary_key=True),
            sa.Column('role', sa.String(10), nullable=False),
            sa.CheckConstraint("role IN ('viewer', 'editor')", name='valid_garage_role'))
    if 'odometer_readings' not in tables:
        op.create_table('odometer_readings', sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('vehicle_id', sa.Integer(), sa.ForeignKey('vehicles.id'), nullable=False),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('date', sa.Date(), nullable=False), sa.Column('reading', sa.Float(), nullable=False),
            sa.Column('notes', sa.Text()), sa.Column('created_at', sa.DateTime()),
            sa.CheckConstraint('reading >= 0', name='valid_odometer_reading'))
        op.create_index('ix_odometer_readings_vehicle_id', 'odometer_readings', ['vehicle_id'])
    columns = {c['name'] for c in sa.inspect(bind).get_columns('vehicles')}
    # Recovery can add a missing column before Alembic runs, but it does not
    # install its foreign key. Check these independently on both databases.
    if 'garage_id' not in columns:
        op.add_column('vehicles', sa.Column('garage_id', sa.Integer(), nullable=True))
    if not any(fk['constrained_columns'] == ['garage_id'] for fk in sa.inspect(bind).get_foreign_keys('vehicles')):
        with op.batch_alter_table('vehicles') as batch:
            batch.create_foreign_key('fk_vehicles_garage_id', 'garages', ['garage_id'], ['id'])
    if 'custodian' not in columns:
        op.add_column('vehicles', sa.Column('custodian', sa.String(100), nullable=True))
    if 'ix_vehicles_garage_id' not in {i['name'] for i in sa.inspect(bind).get_indexes('vehicles')}:
        op.create_index('ix_vehicles_garage_id', 'vehicles', ['garage_id'])


def downgrade():
    op.drop_index('ix_vehicles_garage_id', 'vehicles')
    bind = op.get_bind()
    with op.batch_alter_table('vehicles') as batch:
        for fk in sa.inspect(bind).get_foreign_keys('vehicles'):
            if fk['constrained_columns'] == ['garage_id'] and fk['name']:
                batch.drop_constraint(fk['name'], type_='foreignkey')
        batch.drop_column('garage_id')
        batch.drop_column('custodian')
    op.drop_table('odometer_readings')
    op.drop_table('garage_members')
    op.drop_table('garages')
