"""add original currency to fuel_logs

A fill-up paid in another currency keeps the currency code, the exchange
rate it was converted at and the total in that currency, so the log can
show what was paid abroad while every stored amount stays in the user's
own currency (#417).

Revision ID: d25d8b000957
Revises: 6301081572fc
Create Date: 2026-12-15 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = 'd25d8b000957'
down_revision = '6301081572fc'
branch_labels = None
depends_on = None

COLUMNS = (
    ('original_currency', sa.String(3)),
    ('exchange_rate', sa.Float()),
    ('original_total_cost', sa.Float()),
)


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'fuel_logs' not in inspector.get_table_names():
        return
    existing_cols = [col['name'] for col in inspector.get_columns('fuel_logs')]
    missing = [(name, type_) for name, type_ in COLUMNS if name not in existing_cols]
    if not missing:
        return

    with op.batch_alter_table('fuel_logs', schema=None) as batch_op:
        for name, type_ in missing:
            batch_op.add_column(sa.Column(name, type_, nullable=True))


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'fuel_logs' not in inspector.get_table_names():
        return
    existing_cols = [col['name'] for col in inspector.get_columns('fuel_logs')]
    present = [name for name, _type in COLUMNS if name in existing_cols]
    if not present:
        return

    with op.batch_alter_table('fuel_logs', schema=None) as batch_op:
        for name in reversed(present):
            batch_op.drop_column(name)
