"""Vehicle list cards: current reading, quick actions and garage tabs (#482)."""
import re
from datetime import date

import pytest
from sqlalchemy import event

from app import db
from app.models import (
    User, Vehicle, Garage, GarageMember, FuelLog, Trip, ChargingSession, Expense,
    OdometerReading, TireSet, Tire, TireMeasurement, NO_FUEL_TYPE, ROLE_CONTRIBUTOR, ROLE_VIEWER,
)


def _card_for(html, name):
    for card in html.split('data-testid="vehicle-card"')[1:]:
        if f'>{name}</h3>' in card:
            return card
    raise AssertionError(f'no card for {name}')


def _actions(card):
    return re.findall(r'data-action="([a-z-]+)"', card)


def _odometer(card):
    return card.split('data-testid="card-odometer"')[1].split('</div>')[0]


def _vehicle(owner, name, **kwargs):
    values = dict(owner_id=owner.id, name=name, vehicle_type='car', fuel_type='petrol')
    values.update(kwargs)
    vehicle = Vehicle(**values)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _user(username, role=None):
    user = User(username=username, email=f'{username}@example.com')
    if role:
        user.role = role
    user.set_password('TestPass123!')
    db.session.add(user)
    db.session.commit()
    return user


def _login(client, username):
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': username, 'password': 'TestPass123!'})


def _list(client):
    response = client.get('/vehicles/')
    assert response.status_code == 200
    return response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Current reading
# ---------------------------------------------------------------------------

class TestCardOdometer:
    def test_card_shows_latest_reading_from_any_source(self, auth_client, sample_vehicle, sample_fuel_log):
        db.session.add(OdometerReading(vehicle_id=sample_vehicle.id, date=date(2024, 2, 1), reading=12345))
        db.session.commit()
        odometer = _odometer(_card_for(_list(auth_client), 'Test Car'))
        assert 'Odometer' in odometer
        assert '12345 km' in odometer

    def test_card_matches_the_vehicle_page(self, auth_client, test_user, sample_vehicle):
        db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id, date=date(2026, 2, 1),
                               category='maintenance', description='Oil', cost=60, odometer=23456))
        db.session.commit()
        assert '23456 km' in _odometer(_card_for(_list(auth_client), 'Test Car'))
        assert '23456 km' in auth_client.get(f'/vehicles/{sample_vehicle.id}').get_data(as_text=True)

    def test_card_falls_back_to_the_users_distance_unit(self, auth_client, test_user):
        # test_user prefers miles; a vehicle without its own unit follows that.
        vehicle = _vehicle(test_user, 'Unitless')
        db.session.add(OdometerReading(vehicle_id=vehicle.id, date=date(2024, 2, 1), reading=500))
        db.session.commit()
        assert '500 mi' in _odometer(_card_for(_list(auth_client), 'Unitless'))

    def test_card_groups_digits_per_preference(self, auth_client, test_user, sample_vehicle, sample_fuel_log):
        test_user.thousand_separator = 'comma'
        db.session.commit()
        assert '10,000 km' in _odometer(_card_for(_list(auth_client), 'Test Car'))

    def test_card_without_readings_shows_a_dash(self, auth_client, sample_vehicle):
        assert '&mdash;' in _odometer(_card_for(_list(auth_client), 'Test Car'))

    def test_hours_vehicle_shows_engine_hours(self, auth_client, test_user):
        tractor = _vehicle(test_user, 'Tractor', vehicle_type='tractor', tracking_unit='hours')
        db.session.add(OdometerReading(vehicle_id=tractor.id, date=date(2024, 2, 1), reading=420))
        db.session.commit()
        odometer = _odometer(_card_for(_list(auth_client), 'Tractor'))
        assert 'Engine hours' in odometer
        assert '420 h' in odometer


class TestLastOdometersBatch:
    def test_matches_get_last_odometer_for_every_source(self, app, test_user):
        user = test_user
        fuel = _vehicle(user, 'Fuel', odometer_unit='km')
        trip = _vehicle(user, 'Trip', odometer_unit='km')
        charge = _vehicle(user, 'Charge', fuel_type='electric', odometer_unit='km')
        expense = _vehicle(user, 'Expense', odometer_unit='km')
        tread = _vehicle(user, 'Tread', odometer_unit='km')
        manual = _vehicle(user, 'Manual', odometer_unit='km')
        mixed = _vehicle(user, 'Mixed', odometer_unit='km')
        empty = _vehicle(user, 'Empty', odometer_unit='km')
        db.session.add_all([
            FuelLog(vehicle_id=fuel.id, user_id=user.id, date=date(2024, 1, 1), odometer=100),
            FuelLog(vehicle_id=fuel.id, user_id=user.id, date=date(2024, 2, 1), odometer=250),
            Trip(vehicle_id=trip.id, user_id=user.id, date=date(2024, 1, 1),
                 start_odometer=10, end_odometer=300, purpose='business'),
            Trip(vehicle_id=trip.id, user_id=user.id, date=date(2024, 1, 2),
                 start_odometer=300, end_odometer=None, purpose='business'),
            ChargingSession(vehicle_id=charge.id, user_id=user.id, date=date(2024, 1, 1), odometer=400),
            Expense(vehicle_id=expense.id, user_id=user.id, date=date(2024, 1, 1),
                    category='maintenance', description='Service', cost=1, odometer=500),
            OdometerReading(vehicle_id=manual.id, date=date(2024, 1, 1), reading=700),
            FuelLog(vehicle_id=mixed.id, user_id=user.id, date=date(2024, 1, 1), odometer=800),
            OdometerReading(vehicle_id=mixed.id, date=date(2024, 1, 2), reading=900),
        ])
        tire_set = TireSet(vehicle_id=tread.id, user_id=user.id, name='Summer')
        db.session.add(tire_set)
        db.session.flush()
        tire = Tire(tire_set_id=tire_set.id, label='Front left')
        db.session.add(tire)
        db.session.flush()
        db.session.add(TireMeasurement(tire_id=tire.id, measured_date=date(2024, 1, 1), depth_mm=6, odometer=600))
        db.session.commit()

        vehicles = [fuel, trip, charge, expense, tread, manual, mixed, empty]
        batch = Vehicle.last_odometers(vehicles)
        assert batch == {v.id: v.get_last_odometer() for v in vehicles}
        assert batch[mixed.id] == 900
        assert batch[empty.id] == 0

    def test_uses_tessie_reading_when_enabled(self, app, test_user, monkeypatch):
        from app.services.tessie import TessieService
        monkeypatch.setattr(TessieService, 'is_configured', staticmethod(lambda: True))
        tesla = _vehicle(test_user, 'Tesla', fuel_type='electric', odometer_unit='mi',
                         tessie_enabled=True, tessie_vin='VIN', tessie_last_odometer=1000)
        assert Vehicle.last_odometers([tesla]) == {tesla.id: tesla.get_last_odometer()}
        assert Vehicle.last_odometers([tesla])[tesla.id] == 621

    def test_query_count_does_not_grow_with_vehicles(self, app, test_user):
        for i in range(10):
            _vehicle(test_user, f'V{i}')
        many = Vehicle.query.filter_by(owner_id=test_user.id).all()
        few = many[:2]

        def count(vehicles):
            statements = []

            def record(*args):
                statements.append(args)
            event.listen(db.engine, 'before_cursor_execute', record)
            try:
                Vehicle.last_odometers(vehicles)
            finally:
                event.remove(db.engine, 'before_cursor_execute', record)
            return len(statements)

        assert count(many) == count(few)

    def test_empty_list(self, app):
        assert Vehicle.last_odometers([]) == {}


# ---------------------------------------------------------------------------
# Quick actions
# ---------------------------------------------------------------------------

class TestCardActions:
    @pytest.mark.parametrize('page', ['list', 'detail'])
    def test_fuel_logs_link_opens_only_that_vehicles_logs(
            self, auth_client, test_user, sample_vehicle, sample_fuel_log, page):
        other = _vehicle(test_user, 'Other car')
        other_log = FuelLog(vehicle_id=other.id, user_id=test_user.id,
                            date=date(2024, 1, 16), odometer=20000, volume=20,
                            total_cost=30)
        db.session.add(other_log)
        db.session.commit()
        url = '/vehicles/' if page == 'list' else f'/vehicles/{sample_vehicle.id}'
        html = auth_client.get(url).get_data(as_text=True)
        if page == 'list':
            html = _card_for(html, 'Test Car')
        href = re.search(r'<a href="([^"]+)" data-action="fuel-logs"', html).group(1)
        logs = auth_client.get(href)
        assert logs.status_code == 200
        body = logs.get_data(as_text=True)
        assert f'id="fuel-log-{sample_fuel_log.id}"' in body
        assert f'id="fuel-log-{other_log.id}"' not in body

    @pytest.mark.parametrize('page', ['list', 'detail'])
    def test_fuel_logs_visibility(self, auth_client, test_user, sample_vehicle, page):
        url = '/vehicles/' if page == 'list' else f'/vehicles/{sample_vehicle.id}'
        test_user.role = ROLE_VIEWER
        db.session.commit()
        assert b'data-action="fuel-logs"' in auth_client.get(url).data
        test_user.show_menu_fuel = False
        db.session.commit()
        assert b'data-action="fuel-logs"' not in auth_client.get(url).data
        test_user.show_menu_fuel = True
        sample_vehicle.fuel_type = 'electric'
        db.session.commit()
        assert b'data-action="fuel-logs"' not in auth_client.get(url).data

    def test_petrol_vehicle_gets_fuel_expense_trip_reminder(self, auth_client, sample_vehicle):
        card = _card_for(_list(auth_client), 'Test Car')
        assert _actions(card) == ['fuel-logs', 'fuel', 'expense', 'trip', 'reminder']
        assert f'/fuel/?vehicle={sample_vehicle.id}' in card
        assert f'/fuel/new?vehicle_id={sample_vehicle.id}' in card
        assert f'/expenses/new?vehicle_id={sample_vehicle.id}' in card
        assert f'/trips/new?vehicle_id={sample_vehicle.id}' in card
        assert f'/reminders/new/{sample_vehicle.id}' in card

    def test_ev_gets_charging_instead_of_fuel(self, auth_client, test_user):
        ev = _vehicle(test_user, 'Leaf', fuel_type='electric')
        card = _card_for(_list(auth_client), 'Leaf')
        assert _actions(card) == ['charging', 'expense', 'trip', 'reminder']
        assert f'/charging/new?vehicle_id={ev.id}' in card

    def test_plugin_hybrid_gets_both(self, auth_client, test_user):
        _vehicle(test_user, 'Outlander', fuel_type='plugin_hybrid')
        assert _actions(_card_for(_list(auth_client), 'Outlander')) == [
            'fuel-logs', 'fuel', 'charging', 'expense', 'trip', 'reminder']

    def test_no_fuel_trailer_gets_neither_fuel_nor_charging(self, auth_client, test_user):
        _vehicle(test_user, 'Box Trailer', vehicle_type='trailer', fuel_type=NO_FUEL_TYPE)
        assert _actions(_card_for(_list(auth_client), 'Box Trailer')) == ['expense', 'trip', 'reminder']

    def test_links_open_forms_with_the_vehicle_selected(self, auth_client, test_user, sample_vehicle):
        _vehicle(test_user, 'Other car')
        for url in (f'/fuel/new?vehicle_id={sample_vehicle.id}',
                    f'/expenses/new?vehicle_id={sample_vehicle.id}',
                    f'/trips/new?vehicle_id={sample_vehicle.id}',
                    f'/reminders/new/{sample_vehicle.id}'):
            html = auth_client.get(url).get_data(as_text=True)
            assert re.search(rf'<option value="{sample_vehicle.id}"[^>]*selected', html), url

    def test_hidden_menu_areas_get_no_action(self, auth_client, test_user, sample_vehicle):
        test_user.show_menu_fuel = False
        test_user.show_menu_trips = False
        db.session.commit()
        assert _actions(_card_for(_list(auth_client), 'Test Car')) == ['expense', 'reminder']

    def test_viewer_gets_only_fuel_logs_link(self, client, sample_vehicle):
        viewer = _user('viewer', ROLE_VIEWER)
        sample_vehicle.shared_users.append(viewer)
        db.session.commit()
        _login(client, 'viewer')
        card = _card_for(_list(client), 'Test Car')
        assert _actions(card) == ['fuel-logs']

    def test_contributor_gets_fuel_and_fuel_logs(self, client, sample_vehicle):
        driver = _user('driver', ROLE_CONTRIBUTOR)
        sample_vehicle.shared_users.append(driver)
        db.session.commit()
        _login(client, 'driver')
        assert _actions(_card_for(_list(client), 'Test Car')) == ['fuel-logs', 'fuel']

    def test_garage_viewer_gets_only_fuel_logs_on_that_vehicle(self, client, test_user, sample_vehicle):
        owner = _user('gowner')
        garage = Garage(owner_id=owner.id, name='Shared garage')
        db.session.add(garage)
        db.session.flush()
        sample_vehicle.garage_id = garage.id
        db.session.add(GarageMember(garage_id=garage.id, user_id=test_user.id, role='viewer'))
        db.session.commit()
        _login(client, 'testuser')
        assert _actions(_card_for(_list(client), 'Test Car')) == ['fuel-logs']

    def test_tessie_vehicle_has_no_fuel_action(self, auth_client, test_user, monkeypatch):
        from app.services.tessie import TessieService
        monkeypatch.setattr(TessieService, 'is_configured', staticmethod(lambda: True))
        _vehicle(test_user, 'Tessie hybrid', fuel_type='plugin_hybrid', tessie_enabled=True, tessie_vin='VIN')
        assert 'fuel' not in _actions(_card_for(_list(auth_client), 'Tessie hybrid'))

    def test_actions_are_not_nested_in_the_card_link(self, auth_client, sample_vehicle):
        card = _card_for(_list(auth_client), 'Test Car')
        link = card.split('data-testid="card-actions"')[0]
        assert link.count('<a ') == link.count('</a>')

    def test_other_users_vehicles_get_no_card(self, auth_client, sample_vehicle):
        stranger = _user('stranger')
        _vehicle(stranger, 'Not yours')
        html = _list(auth_client)
        assert 'Not yours' not in html


# ---------------------------------------------------------------------------
# Garage tabs and "Add Garage"
# ---------------------------------------------------------------------------

def _tabs(html):
    return html.split('data-testid="garage-tabs"')[1].split('</form>')[0]


class TestGarageTabs:
    def test_no_garages_no_tabs_and_no_dropdown(self, auth_client, sample_vehicle):
        html = _list(auth_client)
        assert 'data-testid="garage-tabs"' not in html
        assert 'id="active-garage"' not in html

    def test_dropdown_still_on_other_pages(self, auth_client, sample_vehicle):
        assert 'id="active-garage"' not in auth_client.get('/fuel/').get_data(as_text=True)

    def test_tabs_list_every_accessible_garage_and_mark_the_selected_one(self, auth_client, test_user, sample_vehicle):
        home = Garage(owner_id=test_user.id, name='Home')
        work = Garage(owner_id=test_user.id, name='Work')
        db.session.add_all([home, work])
        db.session.commit()
        html = _list(auth_client)
        tabs = _tabs(html)
        assert re.findall(r'name="garage" value="([^"]+)"', tabs) == ['all', 'ungrouped', str(home.id), str(work.id)]
        assert re.search(r'value="all"\s+aria-current="page"', tabs)
        assert 'name="csrf_token"' in tabs
        assert 'method="post"' in html.split('data-testid="garage-tabs"')[0].rsplit('<form', 1)[1]
        assert 'id="active-garage"' not in html
        assert 'Manage garages' in tabs

    def test_tabs_leave_out_garages_the_user_cannot_access(self, auth_client, test_user, sample_vehicle):
        db.session.add(Garage(owner_id=test_user.id, name='Mine'))
        stranger = _user('stranger')
        db.session.add(Garage(owner_id=stranger.id, name='Private garage'))
        db.session.commit()
        html = _list(auth_client)
        assert 'Mine' in _tabs(html)
        assert 'Private garage' not in html

    def test_member_sees_the_shared_garage_tab(self, auth_client, test_user, sample_vehicle):
        owner = _user('gowner')
        garage = Garage(owner_id=owner.id, name='Family')
        db.session.add(garage)
        db.session.flush()
        db.session.add(GarageMember(garage_id=garage.id, user_id=test_user.id, role='viewer'))
        db.session.commit()
        assert 'Family' in _tabs(_list(auth_client))

    def test_clicking_a_tab_selects_the_garage_and_returns(self, auth_client, test_user, sample_vehicle):
        home = Garage(owner_id=test_user.id, name='Home')
        db.session.add(home)
        db.session.flush()
        _vehicle(test_user, 'Garaged car', garage_id=home.id)
        response = auth_client.post('/garages/select', data={'garage': str(home.id), 'next': '/vehicles/?'})
        assert response.status_code == 302
        assert response.headers['Location'].split('?')[0].endswith('/vehicles/')
        html = _list(auth_client)
        assert 'Garaged car' in html
        assert '>Test Car</h3>' not in html
        assert re.search(rf'value="{home.id}"\s+aria-current="page"', _tabs(html))

    def test_tab_for_a_foreign_garage_is_refused(self, auth_client, sample_vehicle):
        stranger = _user('stranger')
        theirs = Garage(owner_id=stranger.id, name='Theirs')
        db.session.add(theirs)
        db.session.commit()
        response = auth_client.post('/garages/select', data={'garage': str(theirs.id), 'next': '/vehicles/'})
        assert response.status_code == 403

    def test_tabs_return_to_the_current_listing(self, auth_client, test_user, sample_vehicle):
        db.session.add(Garage(owner_id=test_user.id, name='Home'))
        sample_vehicle.is_active = False
        db.session.commit()
        html = auth_client.get('/vehicles/?archived=true').get_data(as_text=True)
        assert 'name="next" value="/vehicles/?archived=true"' in _tabs(html)

    def test_add_garage_button_for_writers(self, auth_client):
        html = _list(auth_client)
        before, after = html.split('data-testid="add-garage"', 1)
        assert '/garages/#garage-name' in before.rsplit('<a ', 1)[1]
        assert 'Add Garage' in after.split('</a>')[0]

    @pytest.mark.parametrize('role', [ROLE_VIEWER, ROLE_CONTRIBUTOR])
    def test_no_add_garage_button_for_restricted_roles(self, client, role):
        _user('limited', role)
        _login(client, 'limited')
        assert 'data-testid="add-garage"' not in _list(client)
