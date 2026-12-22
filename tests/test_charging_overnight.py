"""Overnight sessions retain their end date across entry, imports and exports."""
import importlib.util
import io
import json
import csv
import zipfile
from datetime import date, time
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app import db
from app.models import ChargingSession
from app.services.tessie import TessieService


@pytest.mark.parametrize('end_date,end_time,minutes', [
    (None, time(2), 180), (date(2026, 12, 24), time(2), 1620),
    (date(2026, 12, 22), time(23, 30), 30),
])
def test_duration(end_date, end_time, minutes):
    charge = ChargingSession(date=date(2026, 12, 22), start_time=time(23),
                             end_time=end_time, end_date=end_date)
    assert charge.get_duration_minutes() == minutes
    assert charge.to_dict()['duration_minutes'] == minutes


def test_missing_times_and_date_overflow_are_not_durations():
    charge = ChargingSession(date=date(2026, 12, 22), end_time=time(2))
    assert charge.get_duration_minutes() is None
    charge.date = date.max
    charge.start_time = time(23)
    assert charge.get_end_date() is None


def test_web_entry_and_invalid_edit(auth_client, sample_vehicle):
    sample_vehicle.fuel_type = 'electric'
    db.session.commit()
    response = auth_client.post('/charging/new', data={
        'vehicle_id': sample_vehicle.id, 'date': '2026-12-22',
        'start_time': '23:00', 'end_time': '02:00', 'end_date': '2026-12-24',
        'kwh_added': '40', 'total_cost': '12',
    })
    assert response.status_code == 302
    charge = ChargingSession.query.one()
    assert charge.end_date == date(2026, 12, 24)
    assert charge.get_duration_minutes() == 1620
    assert b'27 h 0 min' in auth_client.get('/charging/').data
    assert b'27 h 0 min' in auth_client.get('/fuel/').data
    auth_client.post(f'/charging/{charge.id}/edit', data={
        'date': '2026-12-22', 'start_time': '23:00', 'end_time': '02:00',
        'end_date': '2026-12-22',
    })
    db.session.refresh(charge)
    assert charge.end_date == date(2026, 12, 24)
    assert charge.total_cost == 12


def test_api_end_date_create_update_and_exports(client, auth_client, api_headers, sample_vehicle):
    response = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/charging', headers=api_headers, json={
        'date': '2026-12-22', 'start_time': '23:00', 'end_time': '02:00',
        'end_date': '2026-12-24', 'kwh_added': 40,
    })
    assert response.status_code == 201
    charge = response.get_json()
    assert charge['end_date'] == '2026-12-24'
    assert charge['duration_minutes'] == 1620
    url = f'/api/v1/charging/{charge["id"]}'
    assert client.patch(url, headers=api_headers, json={'end_date': '2026-12-21'}).status_code == 400
    assert client.get(url, headers=api_headers).json['end_date'] == '2026-12-24'
    for path in ('/api/export/json', '/api/export/backup'):
        response = auth_client.get(path)
        if path.endswith('backup'):
            with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
                payload = json.loads(archive.read('data.json'))
        else:
            payload = response.json
        assert payload['vehicles'][0]['charging_sessions'][0]['end_date'] == '2026-12-24'
    assert client.patch(url, headers=api_headers, json={'end_date': None}).json['duration_minutes'] == 180


def test_tessie_retains_actual_end_date():
    charge = TessieService._parse_charge({'started_at': '2026-12-22T23:00:00Z',
                                         'ended_at': '2026-12-24T02:00:00Z'})
    assert charge['end_date'] == date(2026, 12, 24)


def test_csv_and_backup_restore_retain_end_date(auth_client, sample_charging_session, test_user):
    from app.routes.api import create_record
    from tests.test_backup_restore import restore
    charge = sample_charging_session
    charge.start_time, charge.end_time = time(23), time(2)
    charge.end_date = date(2024,2,1)
    db.session.commit()
    response = auth_client.get('/api/export/csv')
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        row = next(csv.DictReader(io.StringIO(archive.read('charging_sessions.csv').decode())))
    imported = create_record('charging_sessions',row,charge.vehicle_id,test_user.id,'YYYY-MM-DD')
    assert imported.end_date == date(2024,2,1)
    backup = auth_client.get('/api/export/json').data
    db.session.delete(charge)
    db.session.commit()
    restore(auth_client,backup)
    assert ChargingSession.query.one().end_date == date(2024,2,1)


def test_tessie_offsets_are_normalised_to_utc():
    charge = TessieService._parse_charge({'started_at': '2026-12-22T23:00:00+02:00',
                                         'ended_at': '2026-12-23T01:00:00Z'})
    assert charge['start_time'] == time(21)
    assert charge['end_date'] == date(2026,12,23)
    assert charge['end_time'] == time(1)


@pytest.mark.parametrize('edited', [False, True])
def test_tessie_resync_backfills_only_unedited_timing(auth_client, sample_charging_session, monkeypatch, edited):
    charge = sample_charging_session
    charge.vehicle.tessie_vin = 'preview-vin'
    charge.date = date(2026,12,22)
    charge.start_time = time(21) if edited else time(23)
    charge.end_time = time(2)
    charge.tessie_charge_id = 'source-1'
    db.session.commit()
    monkeypatch.setattr(TessieService,'is_configured',classmethod(lambda cls: True))
    monkeypatch.setattr(TessieService,'get_charges',classmethod(lambda cls, vin: (True,[{
        'tessie_id':'source-1','date':date(2026,12,22),'start_time':time(23),
        'end_time':time(2),'end_date':date(2026,12,24),
    }])))
    response = auth_client.post(f'/api/vehicles/{charge.vehicle_id}/tessie-import-charges')
    assert response.status_code == 200
    assert ChargingSession.query.count() == 1
    assert charge.end_date == (None if edited else date(2026,12,24))


def test_end_date_migration_is_idempotent_and_preserves_rows(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'migrations/versions/78380a9d1601_charging_end_date.py'
    spec = importlib.util.spec_from_file_location('end_date_migration', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with sa.create_engine('sqlite://').begin() as connection:
        connection.execute(sa.text('CREATE TABLE charging_sessions (id INTEGER PRIMARY KEY, total_cost FLOAT)'))
        connection.execute(sa.text('INSERT INTO charging_sessions VALUES (1, 12)'))
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        assert tuple(connection.execute(sa.text('SELECT * FROM charging_sessions')).one()) == (1, 12, None)
        migration.downgrade()
        assert tuple(connection.execute(sa.text('SELECT * FROM charging_sessions')).one()) == (1, 12)
