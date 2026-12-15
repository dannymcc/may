"""add discount_amount to fuel_logs

A flat monetary discount on a fill-up, such as a loyalty-card reward,
taken off the total after any per-unit discount (#416).

Revision ID: 6301081572fc
Revises: d3b706f4a128
Create Date: 2026-12-15 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '6301081572fc'
down_revision = 'd3b706f4a128'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'fuel_logs' not in inspector.get_table_names():
        return
    existing_cols = [col['name'] for col in inspector.get_columns('fuel_logs')]
    if 'discount_amount' in existing_cols:
        return

    with op.batch_alter_table('fuel_logs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('discount_amount', sa.Float(), nullable=True))


def downgrade():
    with op.batch_alter_table('fuel_logs', schema=None) as batch_op:
        batch_op.drop_column('discount_amount')
