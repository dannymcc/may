"""Trailers, caravans and the "No fuel" fuel type (#398)."""
from datetime import date

from app import db
from app.models import (Vehicle, Expense, FuelLog, Reminder, FUEL_TYPES, VEHICLE_TYPES,
                        NO_FUEL_TYPE)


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
    _trailer(test_user)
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
