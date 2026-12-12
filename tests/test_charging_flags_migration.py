"""Existing charging rows and costs survive repeat startup migration."""
import importlib.util
from pathlib import Path
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_charging_flags_preserve_existing_rows(monkeypatch):
    path=Path(__file__).resolve().parents[1]/'migrations/versions/d3b706f4a128_charging_consumption_flags.py'
    spec=importlib.util.spec_from_file_location('charging_flags_migration',path)
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    with sa.create_engine('sqlite://').begin() as connection:
        connection.execute(sa.text('CREATE TABLE charging_sessions (id INTEGER PRIMARY KEY, kwh_added FLOAT, total_cost FLOAT, notes TEXT)'))
        connection.execute(sa.text("INSERT INTO charging_sessions VALUES (1, 25.5, 6.75, 'preserve')"))
        monkeypatch.setattr(migration,'op',Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        assert tuple(connection.execute(sa.text('SELECT * FROM charging_sessions')).one())==(1,25.5,6.75,'preserve',0,0)
        connection.execute(sa.text('UPDATE charging_sessions SET is_partial=1'))
        migration.upgrade()
        assert connection.execute(sa.text('SELECT is_partial FROM charging_sessions')).scalar()==1
        migration.downgrade()
        assert tuple(connection.execute(sa.text('SELECT * FROM charging_sessions')).one())==(1,25.5,6.75,'preserve')
