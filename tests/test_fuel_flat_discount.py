"""A flat monetary discount on a fill-up, alongside the per-unit one (#416)."""
import io
import json
import zipfile

import pytest

from app import db
from app.models import FuelLog, Vehicle
from app.utils import fuel_price_per_unit, fuel_total_cost
from tests.test_backup_restore import backup_json_bytes, make_backup_data, restore


def _form(vehicle, **fields):
    data = {
        'vehicle_id': str(vehicle.id), 'date': '2026-11-01', 'odometer': '20000',
        'volume': '30.82', 'is_full_tank': 'on',
    }
    data.update(fields)
    return data


def _log(vehicle):
    return FuelLog.query.filter_by(vehicle_id=vehicle.id, odometer=20000.0).one()


class TestArithmetic:
    def test_issue_example(self):
        # 30.82 L at 2.139, 0.06/L off, then 4.73 off the lot.
        assert fuel_total_cost(30.82, 2.139, 0.06, 4.73) == 59.34

    def test_price_adds_both_discounts_back(self):
        assert fuel_price_per_unit(30.82, 59.34, 0.06, 4.73) == 2.139

    def test_without_discounts(self):
        assert fuel_total_cost(40, 1.5) == 60.0
        assert fuel_price_per_unit(40, 60) == 1.5

    def test_total_never_goes_negative(self):
        assert fuel_total_cost(1, 1.0, None, 5.0) == 0.0


class TestWebForm:
    def test_total_is_derived_with_flat_discount(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, price_per_unit='2.139', discount_per_unit='0.06',
            discount_amount='4.73'))
        log = _log(sample_vehicle)
        assert log.discount_amount == 4.73
        assert log.total_cost == 59.34

    def test_price_is_derived_with_flat_discount(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, total_cost='59.34', discount_per_unit='0.06',
            discount_amount='4.73'))
        log = _log(sample_vehicle)
        assert log.price_per_unit == 2.139
        assert log.total_cost == 59.34

    def test_explicit_total_is_kept(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, price_per_unit='2.139', total_cost='60.00',
            discount_amount='4.73'))
        assert _log(sample_vehicle).total_cost == 60.0

    def test_negative_flat_discount_is_rejected(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, price_per_unit='2.139', discount_amount='-1'))
        assert FuelLog.query.filter_by(vehicle_id=sample_vehicle.id).count() == 0

    def test_blank_flat_discount_is_none(self, auth_client, sample_vehicle):
        auth_client.post('/fuel/new', data=_form(
            sample_vehicle, price_per_unit='2.0', discount_amount=''))
        log = _log(sample_vehicle)
        assert log.discount_amount is None
        assert log.total_cost == 61.64

    def test_form_shows_field_and_value(self, auth_client, sample_fuel_log):
        sample_fuel_log.discount_amount = 4.73
        db.session.commit()
        html = auth_client.get(f'/fuel/{sample_fuel_log.id}/edit').get_data(as_text=True)
        assert 'name="discount_amount"' in html
        assert 'value="4.73"' in html
        assert 'discountAmount' in html  # the client-side calculation uses it

    def test_edit_derives_price_with_flat_discount(self, auth_client, sample_fuel_log):
        auth_client.post(f'/fuel/{sample_fuel_log.id}/edit', data={
            'date': '2024-01-15', 'odometer': '10000', 'volume': '30.82',
            'total_cost': '59.34', 'discount_per_unit': '0.06', 'discount_amount': '4.73',
        })
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.discount_amount == 4.73
        assert sample_fuel_log.price_per_unit == 2.139

    def test_edit_clears_flat_discount(self, auth_client, sample_fuel_log):
        sample_fuel_log.discount_amount = 4.73
        db.session.commit()
        auth_client.post(f'/fuel/{sample_fuel_log.id}/edit', data={
            'date': '2024-01-15', 'odometer': '10000', 'volume': '40',
            'price_per_unit': '1.5', 'total_cost': '60', 'discount_amount': '',
        })
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.discount_amount is None

    def test_edit_rejects_negative_flat_discount_when_deriving(self, auth_client, sample_fuel_log):
        auth_client.post(f'/fuel/{sample_fuel_log.id}/edit', data={
            'date': '2024-01-15', 'odometer': '10000', 'volume': '30',
            'total_cost': '50', 'discount_amount': '-3',
        })
        db.session.refresh(sample_fuel_log)
        assert sample_fuel_log.volume == 40.0
        assert sample_fuel_log.discount_amount is None


class TestApi:
    def test_create_reads_and_applies_both_discounts(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', json={
            'date': '2026-11-01', 'odometer': 20000, 'volume': 30.82,
            'price_per_unit': 2.139, 'discount_per_unit': 0.06, 'discount_amount': 4.73,
        }, headers=api_headers)
        assert resp.status_code == 201
        body = resp.get_json()
        assert body['discount_per_unit'] == 0.06
        assert body['discount_amount'] == 4.73
        assert body['total_cost'] == 59.34

    def test_update_and_get(self, client, api_headers, sample_fuel_log):
        resp = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}',
                            json={'discount_amount': 2.5, 'discount_per_unit': 0.05},
                            headers=api_headers)
        assert resp.status_code == 200
        body = client.get(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers).get_json()
        assert body['discount_amount'] == 2.5
        assert body['discount_per_unit'] == 0.05
        resp = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}',
                            json={'discount_amount': None}, headers=api_headers)
        assert resp.get_json()['discount_amount'] is None


class TestExportAndRestore:
    def test_csv_export_includes_discounts(self, auth_client, sample_fuel_log):
        sample_fuel_log.discount_per_unit = 0.06
        sample_fuel_log.discount_amount = 4.73
        db.session.commit()
        resp = auth_client.get('/api/export/csv')
        with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
            lines = zf.read('fuel_logs.csv').decode('utf-8').splitlines()
        header = lines[0].split(',')
        row = lines[1].split(',')
        assert row[header.index('discount_per_unit')] == '0.06'
        assert row[header.index('discount_amount')] == '4.73'

    @pytest.mark.parametrize('path', ['/api/export/json', '/api/export/backup'])
    def test_json_exports_include_discounts(self, auth_client, sample_fuel_log, path):
        sample_fuel_log.discount_per_unit = 0.06
        sample_fuel_log.discount_amount = 4.73
        db.session.commit()
        resp = auth_client.get(path)
        assert resp.status_code == 200
        if path.endswith('backup'):
            with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
                data = json.loads(zf.read('data.json'))
        else:
            data = json.loads(resp.data)
        log = data['vehicles'][0]['fuel_logs'][0]
        assert log['discount_per_unit'] == 0.06
        assert log['discount_amount'] == 4.73

    def test_restore_keeps_discounts(self, auth_client, test_user):
        data = make_backup_data()
        data['vehicles'][0]['fuel_logs'][0].update(
            {'discount_per_unit': 0.06, 'discount_amount': 4.73})
        restore(auth_client, backup_json_bytes(data))
        vehicle = Vehicle.query.filter_by(owner_id=test_user.id).one()
        log = vehicle.fuel_logs.order_by(FuelLog.date).first()
        assert log.discount_per_unit == 0.06
        assert log.discount_amount == 4.73


class TestCsvImport:
    def test_discount_columns_are_offered_and_suggested(self):
        from app.routes.api import auto_suggest_mappings, get_import_fields
        fields = get_import_fields('fuel_logs')
        names = {f['name'] for f in fields}
        assert {'discount_per_unit', 'discount_amount'} <= names
        suggested = auto_suggest_mappings(['discount_per_unit', 'discount_amount'], fields)
        assert set(suggested.values()) == {'discount_per_unit', 'discount_amount'}

    def test_import_keeps_discounts_and_derives_price(self, sample_vehicle, test_user):
        from app.routes.api import create_record
        record = create_record('fuel_logs', {
            'date': '2026-11-01', 'odometer': '20000', 'volume': '30.82',
            'total_cost': '59.34', 'discount_per_unit': '0.06', 'discount_amount': '4.73',
        }, sample_vehicle.id, test_user.id, 'auto')
        assert record.discount_per_unit == 0.06
        assert record.discount_amount == 4.73
        assert record.price_per_unit == pytest.approx(2.139, abs=1e-3)

    def test_import_rejects_negative_discount(self, sample_vehicle, test_user):
        from app.routes.api import create_record
        with pytest.raises(ValueError):
            create_record('fuel_logs', {'date': '2026-11-01', 'volume': '30',
                                        'discount_amount': '-1'},
                          sample_vehicle.id, test_user.id, 'auto')
