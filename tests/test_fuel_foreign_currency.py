"""A fill-up paid in another currency, converted at a given rate (#417)."""
import importlib.util
import io
import json
import math
import zipfile
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app import db
from app.models import FuelLog, User, Vehicle
from app.utils import (
    MAX_EXCHANGE_RATE, clean_currency_code, currency_conversion, format_exchange_rate,
    parse_exchange_rate,
)
from tests.test_backup_restore import backup_json_bytes, make_backup_data, restore

MIGRATION = (Path(__file__).resolve().parents[1]
             / 'migrations/versions/d25d8b000957_add_original_currency_to_fuel_logs.py')


def _form(vehicle, **fields):
    data = {
        'vehicle_id': str(vehicle.id), 'date': '2026-11-01', 'odometer': '20000',
        'volume': '30', 'is_full_tank': 'on',
    }
    data.update(fields)
    return data


def _logs(vehicle):
    return FuelLog.query.filter_by(vehicle_id=vehicle.id, odometer=20000.0).all()


def _log(vehicle):
    return FuelLog.query.filter_by(vehicle_id=vehicle.id, odometer=20000.0).one()


def _converted(log, code='EUR', rate=0.85, total=52.30):
    log.original_currency = code
    log.exchange_rate = rate
    log.original_total_cost = total
    db.session.commit()
    return log


class TestHelpers:
    @pytest.mark.parametrize('raw, expected', [
        ('EUR', 'EUR'), (' eur ', 'EUR'), ('Usd', 'USD'), ('', None), (None, None), ('  ', None),
    ])
    def test_currency_code_is_cleaned(self, raw, expected):
        assert clean_currency_code(raw) == expected

    @pytest.mark.parametrize('raw', ['EU', 'EURO', 'E1R', '€€€', 'EÜR', 'E R'])
    def test_currency_code_must_be_three_letters(self, raw):
        with pytest.raises(ValueError):
            clean_currency_code(raw)

    @pytest.mark.parametrize('raw, expected', [
        ('0.85', 0.85), ('0,85', 0.85), (1.17, 1.17), ('25000', 25000.0), ('', None), (None, None),
    ])
    def test_rate_is_parsed(self, raw, expected):
        assert parse_exchange_rate(raw) == expected

    @pytest.mark.parametrize('raw', ['0', '-1', 'abc', 'nan', 'inf', '-inf', float('nan'),
                                     str(MAX_EXCHANGE_RATE + 1), True])
    def test_rate_must_be_finite_positive_and_bounded(self, raw):
        with pytest.raises(ValueError):
            parse_exchange_rate(raw)

    def test_conversion_needs_a_rate(self):
        assert currency_conversion('EUR', '', 'GBP') == (None, None)

    def test_conversion_is_ignored_for_own_currency(self):
        assert currency_conversion('gbp', '0.85', 'GBP') == (None, None)

    def test_conversion_needs_a_code_with_a_rate(self):
        with pytest.raises(ValueError):
            currency_conversion('', '0.85', 'GBP')

    def test_conversion(self):
        assert currency_conversion('eur', '0.85', 'GBP') == ('EUR', 0.85)

    @pytest.mark.parametrize('rate, shown', [
        (0.85, '0.85'), (1.0, '1'), (1.17345678, '1.1735'), (0.0000312, '0.0000312'),
        (25000.0, '25000'),
    ])
    def test_rate_display(self, rate, shown):
        assert format_exchange_rate(rate) == shown


class TestCreate:
    def test_total_in_other_currency_is_converted(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='eur', exchange_rate='0.85',
            foreign_total_cost='52.30'))
        log = _log(sample_vehicle)
        assert log.total_cost == 44.46
        assert log.price_per_unit == pytest.approx(1.482)
        assert (log.original_currency, log.exchange_rate, log.original_total_cost) == ('EUR', 0.85, 52.30)

    def test_every_amount_is_converted(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='EUR', exchange_rate='0.85',
            foreign_price_per_unit='1.749', foreign_discount_per_unit='0.06',
            foreign_discount_amount='2.00', foreign_sales_tax='8.00'))
        log = _log(sample_vehicle)
        assert log.price_per_unit == pytest.approx(1.487)
        assert log.discount_per_unit == pytest.approx(0.051)
        assert log.discount_amount == pytest.approx(1.70)
        assert log.sales_tax == pytest.approx(6.80)
        # 30 x (1.487 - 0.051) - 1.70, and that back in euros
        assert log.total_cost == pytest.approx(41.38)
        assert log.original_total_cost == pytest.approx(48.68)

    def test_converted_amounts_replace_the_main_ones(self, auth_client, sample_vehicle):
        # The server converts for itself rather than trusting the main fields
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, total_cost='999', original_currency='EUR', exchange_rate='0.85',
            foreign_total_cost='52.30'))
        assert _log(sample_vehicle).total_cost == 44.46

    def test_comma_decimal_rate(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='EUR', exchange_rate='0,85',
            foreign_total_cost='52,30'))
        assert _log(sample_vehicle).total_cost == 44.46

    def test_own_currency_is_ignored(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, total_cost='60', original_currency='gbp', exchange_rate='0.85',
            foreign_total_cost='52.30'))
        log = _log(sample_vehicle)
        assert log.total_cost == 60.0
        assert (log.original_currency, log.exchange_rate, log.original_total_cost) == (None, None, None)

    def test_no_rate_means_no_conversion(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, total_cost='60', original_currency='EUR', exchange_rate='',
            foreign_total_cost='52.30'))
        log = _log(sample_vehicle)
        assert log.total_cost == 60.0
        assert log.original_currency is None

    @pytest.mark.parametrize('rate', ['0', '-0.85', 'abc', 'nan', 'inf', '2000000'])
    def test_invalid_rate_is_rejected(self, auth_client, sample_vehicle, rate):
        resp = auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='EUR', exchange_rate=rate,
            foreign_total_cost='52.30'), follow_redirects=True)
        assert _logs(sample_vehicle) == []
        assert 'exchange rate must be a number' in resp.get_data(as_text=True)

    @pytest.mark.parametrize('code', ['EU', 'EURO', 'E1R', '<b>'])
    def test_invalid_code_is_rejected(self, auth_client, sample_vehicle, code):
        resp = auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency=code, exchange_rate='0.85',
            foreign_total_cost='52.30'), follow_redirects=True)
        assert _logs(sample_vehicle) == []
        assert 'must be three letters' in resp.get_data(as_text=True)

    def test_rate_without_code_is_rejected(self, auth_client, sample_vehicle):
        resp = auth_client.post('/fuel/new', data=_form(
            sample_vehicle, exchange_rate='0.85', foreign_total_cost='52.30'),
            follow_redirects=True)
        assert _logs(sample_vehicle) == []
        assert 'three-letter code' in resp.get_data(as_text=True)

    def test_negative_foreign_amount_is_rejected(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='EUR', exchange_rate='0.85',
            foreign_total_cost='-5'))
        assert _logs(sample_vehicle) == []

    def test_conversion_cannot_overflow_the_ceiling(self, auth_client, sample_vehicle):
        resp = auth_client.post('/fuel/new', data=_form(
            sample_vehicle, original_currency='KWD', exchange_rate='900000',
            foreign_total_cost='50000'), follow_redirects=True)
        assert _logs(sample_vehicle) == []
        assert 'Check the exchange rate' in resp.get_data(as_text=True)

    def test_cannot_log_on_someone_elses_vehicle(self, auth_client, app):
        other = User(username='other', email='other@example.com', currency='GBP')
        other.set_password('OtherPass123!')
        db.session.add(other)
        db.session.commit()
        vehicle = Vehicle(owner_id=other.id, name='Not mine', vehicle_type='car', fuel_type='petrol')
        db.session.add(vehicle)
        db.session.commit()
        auth_client.post('/fuel/new', data=_form(
            vehicle, original_currency='EUR', exchange_rate='0.85', foreign_total_cost='52.30'))
        assert FuelLog.query.filter_by(vehicle_id=vehicle.id).count() == 0


class TestForm:
    def test_new_form_has_collapsed_section(self, auth_client, sample_vehicle):
        html = auth_client.get('/fuel/new').get_data(as_text=True)
        assert '<details id="foreign-currency"' in html
        assert '<details id="foreign-currency" class="sm:col-span-2 rounded-md border border-gray-200 dark:border-gray-700 p-4" >' in html
        assert 'name="exchange_rate"' in html
        assert 'name="foreign_total_cost"' in html
        assert 'GBP per 1 unit of that currency' in html
        # Suggested codes leave out the user's own currency
        assert '<option value="EUR">' in html
        assert '<option value="GBP">' not in html
        assert 'convertForeignAmounts' in html

    def test_edit_reopens_section_with_original_values(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log, total=70.59, rate=0.85)
        html = auth_client.get(f'/fuel/{sample_fuel_log.id}/edit').get_data(as_text=True)
        assert 'p-4" open>' in html
        assert 'value="EUR"' in html
        assert 'value="0.85"' in html
        assert 'value="70.59"' in html
        # 1.5 GBP per unit back in euros
        assert 'value="1.765"' in html

    def test_unconverted_edit_keeps_section_closed(self, auth_client, sample_fuel_log):
        html = auth_client.get(f'/fuel/{sample_fuel_log.id}/edit').get_data(as_text=True)
        assert 'p-4" open>' not in html


class TestEdit:
    def _post(self, client, log, **fields):
        data = {'date': '2024-01-15', 'odometer': '10000', 'volume': '40',
                'price_per_unit': '1.5', 'total_cost': '60'}
        data.update(fields)
        return client.post(f'/fuel/{log.id}/edit', data=data, follow_redirects=True)

    def test_edit_adds_conversion(self, auth_client, sample_fuel_log):
        self._post(auth_client, sample_fuel_log, price_per_unit='', original_currency='usd',
                   exchange_rate='0.8', foreign_total_cost='75')
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.total_cost == 60.0
        assert sample_fuel_log.original_currency == 'USD'
        assert sample_fuel_log.exchange_rate == 0.8
        assert sample_fuel_log.original_total_cost == 75.0

    def test_edit_changes_rate(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        self._post(auth_client, sample_fuel_log, original_currency='EUR', exchange_rate='0.9',
                   foreign_price_per_unit='1.6', foreign_total_cost='64')
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.price_per_unit == pytest.approx(1.44)
        assert sample_fuel_log.total_cost == pytest.approx(57.6)
        assert sample_fuel_log.exchange_rate == 0.9
        assert sample_fuel_log.original_total_cost == 64.0

    def test_clearing_rate_removes_conversion(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        self._post(auth_client, sample_fuel_log, original_currency='EUR', exchange_rate='',
                   foreign_total_cost='52.30')
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.total_cost == 60.0
        assert (sample_fuel_log.original_currency, sample_fuel_log.exchange_rate,
                sample_fuel_log.original_total_cost) == (None, None, None)

    def test_own_currency_clears_conversion(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        self._post(auth_client, sample_fuel_log, original_currency='GBP', exchange_rate='1')
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.original_currency is None

    def test_invalid_rate_leaves_log_untouched(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        self._post(auth_client, sample_fuel_log, total_cost='99', original_currency='EUR',
                   exchange_rate='-1', foreign_total_cost='10')
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.total_cost == 60.0
        assert sample_fuel_log.exchange_rate == 0.85


class TestDisplay:
    def test_fuel_list_shows_what_was_paid(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        html = auth_client.get('/fuel/').get_data(as_text=True)
        assert 'paid 52.30 EUR at 0.85' in html

    def test_vehicle_page_shows_what_was_paid(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        html = auth_client.get(f'/vehicles/{sample_fuel_log.vehicle_id}').get_data(as_text=True)
        assert 'paid 52.30 EUR at 0.85' in html

    def test_unconverted_log_shows_nothing(self, auth_client, sample_fuel_log):
        html = auth_client.get('/fuel/').get_data(as_text=True)
        assert 'paid ' not in html.split('fuel-log-')[1].split('</tr>')[0]


class TestApi:
    def test_create_derives_total_from_original(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', json={
            'date': '2026-11-01', 'odometer': 20000, 'volume': 30,
            'original_currency': 'eur', 'exchange_rate': 0.85, 'original_total_cost': 52.30,
        }, headers=api_headers)
        assert resp.status_code == 201
        body = resp.get_json()
        assert body['total_cost'] == 44.46
        assert body['original_currency'] == 'EUR'
        assert body['exchange_rate'] == 0.85
        assert body['original_total_cost'] == 52.30

    def test_create_derives_original_from_total(self, client, api_headers, sample_vehicle):
        body = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', json={
            'date': '2026-11-01', 'odometer': 20000, 'volume': 30, 'total_cost': 44.46,
            'original_currency': 'EUR', 'exchange_rate': 0.85,
        }, headers=api_headers).get_json()
        assert body['original_total_cost'] == 52.31

    def test_create_ignores_own_currency(self, client, api_headers, sample_vehicle):
        body = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', json={
            'date': '2026-11-01', 'odometer': 20000, 'total_cost': 60,
            'original_currency': 'GBP', 'exchange_rate': 1, 'original_total_cost': 60,
        }, headers=api_headers).get_json()
        assert body['original_currency'] is None
        assert body['exchange_rate'] is None
        assert body['original_total_cost'] is None

    @pytest.mark.parametrize('fields', [
        {'original_currency': 'EU', 'exchange_rate': 0.85},
        {'original_currency': 'EUR', 'exchange_rate': 0},
        {'original_currency': 'EUR', 'exchange_rate': -2},
        {'original_currency': 'EUR', 'exchange_rate': 'nan'},
        {'original_currency': 'EUR', 'exchange_rate': MAX_EXCHANGE_RATE * 2},
        {'exchange_rate': 0.85},
        {'original_currency': 'EUR', 'exchange_rate': 0.85, 'original_total_cost': -1},
    ])
    def test_create_rejects_invalid(self, client, api_headers, sample_vehicle, fields):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', json={
            'date': '2026-11-01', 'odometer': 20000, 'total_cost': 60, **fields,
        }, headers=api_headers)
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'validation_error'
        assert FuelLog.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0

    def test_update_sets_and_clears(self, client, api_headers, sample_fuel_log):
        resp = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}', json={
            'original_currency': 'USD', 'exchange_rate': 0.8,
        }, headers=api_headers)
        assert resp.status_code == 200
        body = client.get(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers).get_json()
        assert (body['original_currency'], body['exchange_rate'], body['original_total_cost']) == ('USD', 0.8, 75.0)
        assert body['total_cost'] == 60.0

        resp = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}', json={'exchange_rate': None},
                            headers=api_headers)
        body = resp.get_json()
        assert (body['original_currency'], body['exchange_rate'], body['original_total_cost']) == (None, None, None)

    def test_update_rejects_invalid_and_changes_nothing(self, client, api_headers, sample_fuel_log):
        resp = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}', json={
            'notes': 'changed', 'original_currency': 'EUR', 'exchange_rate': 'inf',
        }, headers=api_headers)
        assert resp.status_code == 400
        db.session.expire_all()
        log = db.session.get(FuelLog, sample_fuel_log.id)
        assert log.notes != 'changed'
        assert log.exchange_rate is None


class TestExportAndRestore:
    def test_csv_export(self, auth_client, sample_fuel_log):
        _converted(sample_fuel_log)
        resp = auth_client.get('/api/export/csv')
        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            lines = zf.read('fuel_logs.csv').decode('utf-8').splitlines()
        header = lines[0].split(',')
        row = lines[1].split(',')
        assert row[header.index('original_currency')] == 'EUR'
        assert row[header.index('exchange_rate')] == '0.85'
        assert row[header.index('original_total_cost')] == '52.3'

    @pytest.mark.parametrize('path', ['/api/export/json', '/api/export/backup'])
    def test_json_exports(self, auth_client, sample_fuel_log, path):
        _converted(sample_fuel_log)
        resp = auth_client.get(path)
        assert resp.status_code == 200
        if path.endswith('backup'):
            with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
                data = json.loads(zf.read('data.json'))
        else:
            data = json.loads(resp.data)
        log = data['vehicles'][0]['fuel_logs'][0]
        assert (log['original_currency'], log['exchange_rate'], log['original_total_cost']) == ('EUR', 0.85, 52.3)

    def test_backup_round_trip(self, auth_client, sample_fuel_log, test_user):
        _converted(sample_fuel_log)
        resp = auth_client.get('/api/export/json')
        data = json.loads(resp.data)
        vehicle = db.session.get(Vehicle, sample_fuel_log.vehicle_id)
        db.session.delete(sample_fuel_log)
        db.session.commit()
        restore(auth_client, json.dumps(data).encode('utf-8'))
        log = vehicle.fuel_logs.one()
        assert (log.original_currency, log.exchange_rate, log.original_total_cost) == ('EUR', 0.85, 52.3)

    def test_restore_keeps_conversion(self, auth_client, test_user):
        data = make_backup_data()
        data['vehicles'][0]['fuel_logs'][0].update(
            {'original_currency': 'eur', 'exchange_rate': 0.85, 'original_total_cost': 52.3})
        restore(auth_client, backup_json_bytes(data))
        vehicle = Vehicle.query.filter_by(owner_id=test_user.id).one()
        log = vehicle.fuel_logs.order_by(FuelLog.date).first()
        assert (log.original_currency, log.exchange_rate, log.original_total_cost) == ('EUR', 0.85, 52.3)

    def test_restore_drops_invalid_values(self, auth_client, test_user):
        data = make_backup_data()
        data['vehicles'][0]['fuel_logs'][0].update(
            {'original_currency': '<script>', 'exchange_rate': -3})
        restore(auth_client, backup_json_bytes(data))
        vehicle = Vehicle.query.filter_by(owner_id=test_user.id).one()
        log = vehicle.fuel_logs.order_by(FuelLog.date).first()
        assert log.original_currency is None
        assert log.exchange_rate is None
        assert not log.has_currency_conversion


class TestMigration:
    def _load(self):
        spec = importlib.util.spec_from_file_location('original_currency_migration', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def test_chained_from_flat_discount(self):
        migration = self._load()
        assert migration.revision == 'd25d8b000957'
        assert migration.down_revision == '6301081572fc'

    def test_upgrade_is_idempotent_and_keeps_rows(self, monkeypatch):
        migration = self._load()
        with sa.create_engine('sqlite://').begin() as connection:
            connection.execute(sa.text('CREATE TABLE fuel_logs (id INTEGER PRIMARY KEY, total_cost FLOAT)'))
            connection.execute(sa.text('INSERT INTO fuel_logs VALUES (1, 44.46)'))
            monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
            migration.upgrade()
            migration.upgrade()
            row = connection.execute(sa.text('SELECT * FROM fuel_logs')).mappings().one()
            assert dict(row) == {'id': 1, 'total_cost': 44.46, 'original_currency': None,
                                 'exchange_rate': None, 'original_total_cost': None}
            migration.downgrade()
            assert tuple(connection.execute(sa.text('SELECT * FROM fuel_logs')).one()) == (1, 44.46)

    def test_model_has_columns(self):
        columns = FuelLog.__table__.columns
        assert isinstance(columns['original_currency'].type, sa.String)
        assert columns['original_currency'].type.length == 3
        for name in ('original_currency', 'exchange_rate', 'original_total_cost'):
            assert columns[name].nullable


def test_conversion_guard_rejects_bad_stored_rate(sample_fuel_log):
    sample_fuel_log.original_currency = 'EUR'
    sample_fuel_log.exchange_rate = float('inf')
    assert not sample_fuel_log.has_currency_conversion
    assert sample_fuel_log.in_original_currency(60) is None
    sample_fuel_log.exchange_rate = 0.85
    assert math.isclose(sample_fuel_log.in_original_currency(60), 70.59)


@pytest.mark.parametrize('amount, rate, places, expected', [
    (52.30, 0.85, 2, 44.46), (1.749, 0.85, 3, 1.487), (0.06, 0.85, 3, 0.051), (50000, 25000, 2, 1_250_000_000.0),
])
def test_convert_currency_rounds_half_up(amount, rate, places, expected):
    from app.utils import convert_currency
    assert convert_currency(amount, rate, places) == expected
