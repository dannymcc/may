"""Trailers, caravans and the "No fuel" fuel type (#398)."""
import io
from datetime import date

import pytest

from app import db
from app.models import (Vehicle, Expense, FuelLog, FuelStation, FuelPriceHistory, ChargingSession,
                        Reminder, FUEL_TYPES, VEHICLE_TYPES, NO_FUEL_TYPE, TOWED_VEHICLE_TYPES,
                        resolve_price_fuel_type)


def _trailer(user, **kwargs):
    values = dict(owner_id=user.id, name='Box Trailer', vehicle_type='trailer',
                  fuel_type=NO_FUEL_TYPE, tracking_unit='mileage')
    values.update(kwargs)
    vehicle = Vehicle(**values)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def test_new_types_and_fuel_option_are_offered(auth_client):
    assert {'trailer', 'caravan'} <= {value for value, _ in VEHICLE_TYPES}
    assert NO_FUEL_TYPE == 'none' and 'none' in dict(FUEL_TYPES)
    page = auth_client.get('/vehicles/new').get_data(as_text=True)
    assert 'value="trailer"' in page and 'value="caravan"' in page
    assert 'value="none"' in page
    # "No fuel" is a primary choice only: it is not a second fuel.
    secondary = page.split('id="secondary_fuel_type"', 1)[1].split('</select>', 1)[0]
    assert 'value="none"' not in secondary


def test_unpowered_vehicle_predicates(app, test_user):
    trailer = _trailer(test_user)
    assert trailer.is_unpowered()
    assert not trailer.uses_fuel()
    assert not trailer.uses_charging()
    assert not trailer.is_electric()
    petrol = Vehicle(owner_id=test_user.id, name='Car', vehicle_type='car', fuel_type='petrol')
    assert petrol.uses_fuel() and not petrol.is_unpowered()


def test_create_caravan_with_no_fuel_drops_secondary_fuel(auth_client, test_user):
    response = auth_client.post('/vehicles/new', data={
        'name': 'Tourer', 'vehicle_type': 'caravan', 'fuel_type': 'none',
        'secondary_fuel_type': 'adblue', 'tracking_unit': 'mileage'})
    assert response.status_code == 302
    caravan = Vehicle.query.filter_by(name='Tourer').one()
    assert caravan.vehicle_type == 'caravan'
    assert caravan.fuel_type == 'none'
    assert caravan.secondary_fuel_type is None
    assert str(caravan.vehicle_type_label) == 'Caravan'


def test_edit_to_no_fuel_drops_secondary_fuel(auth_client, test_user, sample_vehicle):
    sample_vehicle.secondary_fuel_type = 'lpg'
    db.session.commit()
    auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
        'name': 'Test Car', 'vehicle_type': 'trailer', 'fuel_type': 'none',
        'secondary_fuel_type': 'lpg', 'tracking_unit': 'mileage', 'is_active': 'on'})
    db.session.refresh(sample_vehicle)
    assert sample_vehicle.fuel_type == 'none'
    assert sample_vehicle.secondary_fuel_type is None


def test_vehicle_page_hides_fuel_and_charging(auth_client, test_user):
    trailer = _trailer(test_user)
    db.session.add(Expense(vehicle_id=trailer.id, user_id=test_user.id, date=date(2026, 1, 5),
                           category='tires', description='New tyres', cost=120))
    db.session.commit()
    page = auth_client.get(f'/vehicles/{trailer.id}').get_data(as_text=True)
    assert 'Box Trailer' in page
    for hidden in ('Add Fuel Log', 'Add Charging', 'Total Fuel Cost', 'Total Charging Cost',
                   'Avg. Consumption', 'Fuel Consumption Trend', 'Fuel Price Trend',
                   'No fuel logs yet.', '/fuel/new', '/charging/new'):
        assert hidden not in page, hidden
    # Everything a trailer does need is still there.
    for shown in ('Add Expense', 'Add Reminder', 'Other Expenses', 'New tyres', 'No fuel'):
        assert shown in page, shown


def test_vehicle_page_keeps_fuel_logs_recorded_before_the_change(auth_client, test_user):
    trailer = _trailer(test_user)
    db.session.add(FuelLog(vehicle_id=trailer.id, user_id=test_user.id, date=date(2025, 1, 1),
                           odometer=100, volume=10, total_cost=15))
    db.session.commit()
    page = auth_client.get(f'/vehicles/{trailer.id}').get_data(as_text=True)
    assert 'Fuel Logs' in page
    assert 'Add Fuel Log' not in page


def test_fuel_forms_leave_out_unpowered_vehicles(auth_client, test_user, sample_vehicle):
    trailer = _trailer(test_user)
    for path in ('/fuel/new', '/fuel/quick'):
        page = auth_client.get(path).get_data(as_text=True)
        assert 'Test Car' in page
        assert 'Box Trailer' not in page, path
    response = auth_client.post('/fuel/new', data={
        'vehicle_id': trailer.id, 'date': '2026-01-01', 'odometer': '10',
        'volume': '5', 'total_cost': '7'})
    assert response.status_code == 302
    assert trailer.fuel_logs.count() == 0


def test_fuel_form_with_only_unpowered_vehicles_redirects(auth_client, test_user):
    # Not to "add a vehicle first": the user has one, it just takes no fuel.
    _trailer(test_user)
    for path in ('/fuel/new', '/fuel/quick'):
        response = auth_client.get(path)
        assert response.status_code == 302
        assert response.headers['Location'].endswith('/vehicles/'), path
    page = auth_client.get('/vehicles/').get_data(as_text=True)
    assert 'None of your vehicles takes fuel.' in page


def test_fuel_form_with_no_vehicles_still_asks_for_one(auth_client):
    response = auth_client.get('/fuel/new')
    assert response.status_code == 302
    assert '/vehicles/new' in response.headers['Location']


def test_charging_form_leaves_out_unpowered_vehicles(auth_client, test_user):
    _trailer(test_user)
    ev = Vehicle(owner_id=test_user.id, name='Leaf', vehicle_type='car', fuel_type='electric')
    db.session.add(ev)
    db.session.commit()
    page = auth_client.get('/charging/new').get_data(as_text=True)
    assert 'Leaf' in page and 'Box Trailer' not in page


def test_statistics_page_has_no_fuel_section(auth_client, test_user):
    trailer = _trailer(test_user)
    db.session.add(Expense(vehicle_id=trailer.id, user_id=test_user.id, date=date(2026, 1, 5),
                           category='tires', description='New tyres', cost=120, odometer=500))
    db.session.commit()
    response = auth_client.get(f'/vehicles/{trailer.id}/statistics')
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert 'Monthly costs' in page
    assert 'Fill-ups' not in page and 'Avg. Consumption' not in page


def test_reminders_and_tires_work_for_a_trailer(auth_client, test_user):
    trailer = _trailer(test_user)
    response = auth_client.post('/reminders/new', data={
        'vehicle_id': trailer.id, 'title': 'Wheel bearings', 'reminder_type': 'service',
        'due_date': '2027-01-01', 'recurrence': 'none'})
    assert response.status_code == 302
    assert Reminder.query.filter_by(vehicle_id=trailer.id).count() == 1
    assert auth_client.get('/tires/').status_code == 200


# ---------------------------------------------------------------------------
# Follow-ups to the first pass: every way in refuses a fill-up or a charge
# ---------------------------------------------------------------------------

def _fill_up(**overrides):
    data = {'date': '2026-01-01', 'odometer': '1000', 'volume': '40',
            'price_per_unit': '1.5', 'total_cost': '60', 'is_full_tank': 'on'}
    data.update(overrides)
    return data


def test_towed_types_are_marked_for_the_form_script(auth_client, test_user):
    assert TOWED_VEHICLE_TYPES == ('trailer', 'caravan')
    trailer = _trailer(test_user)
    for path in ('/vehicles/new', f'/vehicles/{trailer.id}/edit'):
        page = auth_client.get(path).get_data(as_text=True)
        assert 'data-towed-types="trailer,caravan"' in page, path
        assert 'fuelBeforeTowed' in page, path


def test_posting_fuel_for_a_trailer_says_why(auth_client, test_user, sample_vehicle):
    trailer = _trailer(test_user)
    response = auth_client.post('/fuel/new', data=_fill_up(vehicle_id=trailer.id),
                                follow_redirects=True)
    assert response.status_code == 200
    assert 'Box Trailer has no fuel, so fuel cannot be logged for it.' in response.get_data(as_text=True)
    assert FuelLog.query.count() == 0


def test_quick_entry_refuses_a_trailer(auth_client, test_user, sample_vehicle):
    trailer = _trailer(test_user)
    response = auth_client.post('/fuel/quick', data=_fill_up(vehicle_id=trailer.id),
                                follow_redirects=True)
    assert 'Box Trailer has no fuel' in response.get_data(as_text=True)
    assert FuelLog.query.count() == 0


def test_posting_fuel_for_someone_elses_trailer_names_nothing(auth_client, test_user, sample_vehicle):
    from app.models import User
    other = User(username='other', email='other@example.com')
    other.set_password('TestPass123!')
    db.session.add(other)
    db.session.commit()
    theirs = _trailer(other, name='Secret Trailer')
    response = auth_client.post('/fuel/new', data=_fill_up(vehicle_id=theirs.id),
                                follow_redirects=True)
    page = response.get_data(as_text=True)
    assert 'Secret Trailer' not in page
    assert 'Access denied' in page
    assert FuelLog.query.count() == 0


def test_moving_a_fill_up_onto_a_trailer_is_refused(auth_client, test_user, sample_fuel_log):
    trailer = _trailer(test_user)
    original = sample_fuel_log.vehicle_id
    response = auth_client.post(f'/fuel/{sample_fuel_log.id}/edit',
                                data=_fill_up(vehicle_id=trailer.id), follow_redirects=True)
    assert 'Box Trailer has no fuel' in response.get_data(as_text=True)
    assert db.session.get(FuelLog, sample_fuel_log.id).vehicle_id == original
    # The edit form doesn't offer it either.
    page = auth_client.get(f'/fuel/{sample_fuel_log.id}/edit').get_data(as_text=True)
    picker = page.split('name="vehicle_id"', 1)[1].split('</select>', 1)[0]
    assert 'Box Trailer' not in picker


def test_fill_up_kept_from_before_the_switch_stays_editable(auth_client, test_user, sample_fuel_log):
    vehicle = sample_fuel_log.vehicle
    vehicle.fuel_type = NO_FUEL_TYPE
    db.session.commit()
    page = auth_client.get(f'/fuel/{sample_fuel_log.id}/edit').get_data(as_text=True)
    picker = page.split('name="vehicle_id"', 1)[1].split('</select>', 1)[0]
    assert f'value="{vehicle.id}"' in picker
    response = auth_client.post(f'/fuel/{sample_fuel_log.id}/edit',
                                data=_fill_up(vehicle_id=vehicle.id, volume='41', total_cost='61.5'))
    assert response.status_code == 302
    assert db.session.get(FuelLog, sample_fuel_log.id).volume == 41
    # Its list and filter still show it.
    assert auth_client.get('/fuel/').status_code == 200


def test_no_fuel_is_never_a_fill_up_fuel(auth_client, test_user, sample_vehicle):
    auth_client.post('/fuel/new', data=_fill_up(vehicle_id=sample_vehicle.id, fuel_type='none'))
    log = FuelLog.query.one()
    assert log.fuel_type is None
    assert log.effective_fuel_type == 'petrol'


def test_no_fuel_names_no_price_series():
    assert resolve_price_fuel_type(None, 'none') == 'petrol'
    assert resolve_price_fuel_type('none', 'diesel') == 'diesel'
    assert resolve_price_fuel_type('lpg', 'none') == 'lpg'


def test_fuel_list_filter_leaves_out_trailers_without_fill_ups(auth_client, test_user, sample_fuel_log):
    _trailer(test_user)
    Vehicle_ = Vehicle(owner_id=test_user.id, name='Second car', vehicle_type='car', fuel_type='diesel')
    db.session.add(Vehicle_)
    db.session.commit()
    page = auth_client.get('/fuel/').get_data(as_text=True)
    assert 'Second car' in page
    assert 'Box Trailer' not in page


def test_posting_a_charge_for_a_trailer_is_refused(auth_client, test_user):
    trailer = _trailer(test_user)
    db.session.add(Vehicle(owner_id=test_user.id, name='Leaf', vehicle_type='car', fuel_type='electric'))
    db.session.commit()
    response = auth_client.post('/charging/new', data={
        'vehicle_id': trailer.id, 'date': '2026-01-01', 'kwh_added': '20'}, follow_redirects=True)
    assert 'Box Trailer has no fuel, so charging cannot be logged for it.' in response.get_data(as_text=True)
    assert ChargingSession.query.count() == 0


class TestApi:
    def test_towed_types_default_to_no_fuel(self, client, api_headers):
        for vehicle_type in ('trailer', 'caravan'):
            response = client.post('/api/v1/vehicles', headers=api_headers,
                                   json={'name': vehicle_type, 'vehicle_type': vehicle_type})
            assert response.status_code == 201
            assert response.get_json()['fuel_type'] == 'none'

    def test_explicit_fuel_and_cars_are_unchanged(self, client, api_headers):
        response = client.post('/api/v1/vehicles', headers=api_headers,
                               json={'name': 'Gen', 'vehicle_type': 'trailer', 'fuel_type': 'diesel'})
        assert response.get_json()['fuel_type'] == 'diesel'
        response = client.post('/api/v1/vehicles', headers=api_headers,
                               json={'name': 'Car', 'vehicle_type': 'car'})
        assert response.get_json()['fuel_type'] == 'petrol'

    def test_fuel_log_for_a_trailer_is_refused(self, client, api_headers, test_user):
        trailer = _trailer(test_user)
        response = client.post(f'/api/v1/vehicles/{trailer.id}/fuel', headers=api_headers,
                               json={'date': '2026-01-01', 'odometer': 1000, 'volume': 10})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'no_fuel'
        assert FuelLog.query.count() == 0

    def test_charging_session_for_a_trailer_is_refused(self, client, api_headers, test_user):
        trailer = _trailer(test_user)
        response = client.post(f'/api/v1/vehicles/{trailer.id}/charging', headers=api_headers,
                               json={'date': '2026-01-01', 'kwh_added': 10})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'no_fuel'
        assert ChargingSession.query.count() == 0

    def test_no_fuel_is_not_a_fill_up_fuel(self, client, api_headers, sample_vehicle, sample_fuel_log):
        response = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/fuel', headers=api_headers,
                               json={'date': '2026-01-01', 'odometer': 1000, 'volume': 10,
                                     'fuel_type': 'none'})
        assert response.status_code == 400
        response = client.patch(f'/api/v1/fuel/{sample_fuel_log.id}', headers=api_headers,
                                json={'fuel_type': 'none'})
        assert response.status_code == 400
        assert db.session.get(FuelLog, sample_fuel_log.id).fuel_type != 'none'

    def test_expenses_still_work_for_a_trailer(self, client, api_headers, test_user):
        trailer = _trailer(test_user)
        response = client.post(f'/api/v1/vehicles/{trailer.id}/expenses', headers=api_headers,
                               json={'date': '2026-01-01', 'category': 'maintenance',
                                     'description': 'Bearings', 'cost': 80})
        assert response.status_code == 201

    def test_home_assistant_refuses_fuel_for_a_trailer(self, client, test_user):
        trailer = _trailer(test_user)
        api_key = test_user.generate_api_key()
        db.session.commit()
        response = client.post('/api/ha/fuel/add', headers={'Authorization': f'Bearer {api_key}'}, json={
            'vehicle_id': trailer.id, 'date': '2026-01-01', 'odometer': 1000,
            'volume': 10, 'price_per_unit': 1.5, 'total_cost': 15})
        assert response.status_code == 400
        assert FuelLog.query.count() == 0


class TestCsvImport:
    def _preview(self, client, vehicle, data_type):
        return client.post('/api/import/csv/preview', data={
            'data_type': data_type, 'vehicle_id': vehicle.id,
            'file': (io.BytesIO(b'date,cost\n2026-01-01,10\n'), 'data.csv'),
        }, content_type='multipart/form-data', follow_redirects=True)

    @pytest.mark.parametrize('data_type', ['fuel_logs', 'charging_sessions'])
    def test_fuel_and_charging_imports_refused(self, auth_client, test_user, data_type):
        trailer = _trailer(test_user)
        page = self._preview(auth_client, trailer, data_type).get_data(as_text=True)
        assert ('Box Trailer has no fuel, so fuel logs and charging sessions cannot be '
                'imported for it.') in page

    def test_expense_import_allowed(self, auth_client, test_user):
        trailer = _trailer(test_user)
        page = self._preview(auth_client, trailer, 'expenses').get_data(as_text=True)
        assert 'cannot be imported' not in page

    def test_execute_refused(self, auth_client, test_user):
        trailer = _trailer(test_user)
        response = auth_client.post('/api/import/csv/execute', data={
            'data_type': 'fuel_logs', 'vehicle_id': trailer.id}, follow_redirects=True)
        assert 'cannot be imported for it' in response.get_data(as_text=True)


def test_pdf_report_template_has_no_fuel_figures_for_a_trailer(app, test_user):
    from flask import render_template
    trailer = _trailer(test_user)
    stats = {'total_cost': 0, 'total_fuel_cost': 0, 'total_expense_cost': 0,
             'total_distance': 0, 'avg_consumption': None, 'fuel_logs_count': 0}
    with app.test_request_context():
        from flask_login import login_user
        login_user(test_user)
        html = render_template('vehicles/report_pdf.html', vehicle=trailer, user=test_user, stats=stats,
                               fuel_logs=[], expenses=[], specs=[], parts=[], part_type_labels={},
                               branding={'app_name': 'May'}, include_receipts=False, receipts=[],
                               receipts_omitted=0, generated_at=None)
    assert 'Fuel Cost' not in html
    assert 'Avg. Consumption' not in html
    assert 'Other Expenses' in html


def test_dashboard_shows_trailer_with_its_icon(auth_client, test_user):
    _trailer(test_user)
    page = auth_client.get('/dashboard').get_data(as_text=True)
    assert 'Box Trailer' in page
    assert 'Trailer/caravan (#398)' not in page  # a Jinja comment, never rendered
    assert 'M3 15V7a1 1 0 011-1h12a1 1 0 011 1v8H3z' in page
