"""Existing SQLite records survive migration and keep monotonic identities."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


@pytest.mark.parametrize('table', ['notes', 'reminders'])
def test_stable_ids_migration_preserves_rows_and_sequence(monkeypatch, table):
    path = (Path(__file__).resolve().parents[1] / 'migrations/versions/'
            '91ec486a0001_stable_note_reminder_ids.py')
    spec = importlib.util.spec_from_file_location('stable_ids_migration', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with sa.create_engine('sqlite://').begin() as connection:
        connection.execute(sa.text(
            f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, content TEXT NOT NULL)'))
        connection.execute(sa.text(f"INSERT INTO {table} VALUES (7, 'preserve')"))
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        assert tuple(connection.execute(sa.text(f'SELECT * FROM {table}')).one()) == (7, 'preserve')
        connection.execute(sa.text(f'DELETE FROM {table} WHERE id=7'))
        migration.upgrade()  # Startup may run again after deletion.
        connection.execute(sa.text(f"INSERT INTO {table} (content) VALUES ('replacement')"))
        new_id = connection.execute(sa.text(f'SELECT id FROM {table}')).scalar()
        assert new_id > 7
        migration.downgrade()
        assert tuple(connection.execute(sa.text(f'SELECT * FROM {table}')).one()) == (new_id, 'replacement')
        migration.upgrade()
        assert connection.execute(sa.text(f'SELECT count(*) FROM {table}')).scalar() == 1
