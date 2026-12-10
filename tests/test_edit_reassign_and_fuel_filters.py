"""Moving records between vehicles (#460), charging order on /fuel (#457),
Fuel Logs filters and totals (#452), the Spare Parts category (#441) and the
HVO100 diesel grade (#443)."""
from datetime import date

import pytest

from app import db
from app.models import (
    ChargingSession, Expense, EXPENSE_CATEGORIES, FuelLog, FuelPriceHistory, FuelStation,
    Trip, User, Vehicle, clean_fuel_grade, fuel_type_label,
)


def _vehicle(owner, name, fuel_type='petrol'):
    vehicle = Vehicle(owner_id=owner.id, name=name, vehicle_type='car',
                      fuel_type=fuel_type, odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


@pytest.fixture
def second_vehicle(app, test_user):
    return _vehicle(test_user, 'Second Car')


@pytest.fixture
def stranger_vehicle(app):
    other = User(username='stranger', email='stranger@example.com')
    other.set_password('Password123!')
    db.session.add(other)
    db.session.commit()
    return _vehicle(other, 'Not Yours')


def _expense(user, vehicle):
    expense = Expense(vehicle_id=vehicle.id, user_id=user.id, date=date(2026, 12, 1),
                      category='maintenance', description='Oil', cost=50.0)
    db.session.add(expense)
    db.session.commit()
    return expense


class TestMoveExpenseToAnotherVehicle:
    def _post(self, client, expense, vehicle_id):
        return client.post(f'/expenses/{expense.id}/edit', data={
            'vehicle_id': str(vehicle_id), 'date': '2026-12-01', 'category': 'maintenance',
            'description': 'Oil', 'cost': '50',
        })

    def test_vehicle_change_is_saved(self, auth_client, test_user, sample_vehicle, second_vehicle):
        expense = _expense(test_user, sample_vehicle)
        assert self._post(auth_client, expense, second_vehicle.id).status_code == 302
        assert db.session.get(Expense, expense.id).vehicle_id == second_vehicle.id

    def test_inaccessible_vehicle_is_ignored(self, auth_client, test_user, sample_vehicle,
                                             stranger_vehicle):
        expense = _expense(test_user, sample_vehicle)
        self._post(auth_client, expense, stranger_vehicle.id)
        assert db.session.get(Expense, expense.id).vehicle_id == sample_vehicle.id


class TestMoveTripAndChargingSession:
    def test_trip_vehicle_change_is_saved(self, auth_client, test_user, sample_vehicle,
                                          second_vehicle, stranger_vehicle):
        trip = Trip(vehicle_id=sample_vehicle.id, user_id=test_user.id, date=date(2026, 12, 1),
                    start_odometer=100, end_odometer=150, purpose='personal')
        db.session.add(trip)
        db.session.commit()
        form = {'date': '2026-12-01', 'start_odometer': '100', 'end_odometer': '150',
                'purpose': 'personal'}
        auth_client.post(f'/trips/{trip.id}/edit', data={**form, 'vehicle_id': str(stranger_vehicle.id)})
        assert db.session.get(Trip, trip.id).vehicle_id == sample_vehicle.id
        auth_client.post(f'/trips/{trip.id}/edit', data={**form, 'vehicle_id': str(second_vehicle.id)})
        assert db.session.get(Trip, trip.id).vehicle_id == second_vehicle.id

    def test_charging_session_moves_only_to_a_vehicle_that_charges(self, auth_client, test_user):
        ev_one = _vehicle(test_user, 'EV One', 'electric')
        ev_two = _vehicle(test_user, 'EV Two', 'electric')
        petrol = _vehicle(test_user, 'Petrol Car', 'petrol')
        session = ChargingSession(vehicle_id=ev_one.id, user_id=test_user.id,
                                  date=date(2026, 12, 1), kwh_added=20)
        db.session.add(session)
        db.session.commit()
        form = {'date': '2026-12-01', 'kwh_added': '20'}
        auth_client.post(f'/charging/{session.id}/edit', data={**form, 'vehicle_id': str(petrol.id)})
        assert db.session.get(ChargingSession, session.id).vehicle_id == ev_one.id
        auth_client.post(f'/charging/{session.id}/edit', data={**form, 'vehicle_id': str(ev_two.id)})
        assert db.session.get(ChargingSession, session.id).vehicle_id == ev_two.id


class TestChargingOrderOnFuelPage:
    def test_same_day_sessions_are_ordered_by_odometer(self, auth_client, test_user):
        ev = _vehicle(test_user, 'EV', 'electric')
        # Inserted lowest first, so insertion order would put 3460 on top.
        for odometer in (3460, 3486):
            db.session.add(ChargingSession(vehicle_id=ev.id, user_id=test_user.id,
                                           date=date(2026, 12, 5), odometer=odometer, kwh_added=10))
        db.session.commit()
        body = auth_client.get('/fuel/').get_data(as_text=True)
        assert body.index('3486 km') < body.index('3460 km')


def _fill_up(user, vehicle, day, volume, cost):
    log = FuelLog(vehicle_id=vehicle.id, user_id=user.id, date=day, odometer=1000 + day.toordinal() % 1000,
                  volume=volume, price_per_unit=cost / volume, total_cost=cost)
    db.session.add(log)
    db.session.commit()
    return log


class TestFuelLogFilters:
    @pytest.fixture
    def logs(self, test_user, sample_vehicle, second_vehicle):
        _fill_up(test_user, sample_vehicle, date(2026, 10, 5), 40, 60.0)
        _fill_up(test_user, sample_vehicle, date(2026, 11, 5), 30, 45.0)
        _fill_up(test_user, second_vehicle, date(2026, 11, 20), 20, 31.0)

    def _totals(self, body):
        return body.split('id="fuel-totals"')[1].split('</dl>')[0]

    def test_unfiltered_totals_cover_every_fill_up(self, auth_client, logs):
        totals = self._totals(auth_client.get('/fuel/').get_data(as_text=True))
        assert '>3<' in totals
        assert '90.0' in totals
        assert '136.00' in totals

    def test_vehicle_filter(self, auth_client, logs, second_vehicle):
        body = auth_client.get(f'/fuel/?vehicle={second_vehicle.id}').get_data(as_text=True)
        totals = self._totals(body)
        assert '>1<' in totals and '31.00' in totals
        assert 'Clear' in body

    def test_period_filter_swaps_reversed_bounds(self, auth_client, logs):
        body = auth_client.get('/fuel/?from=2026-11-30&to=2026-11-01').get_data(as_text=True)
        totals = self._totals(body)
        assert '>2<' in totals and '76.00' in totals

    def test_vehicle_of_another_user_is_ignored(self, auth_client, logs, stranger_vehicle):
        body = auth_client.get(f'/fuel/?vehicle={stranger_vehicle.id}').get_data(as_text=True)
        assert '>3<' in self._totals(body)

    def test_no_matches_says_so(self, auth_client, logs):
        body = auth_client.get('/fuel/?from=2020-01-01&to=2020-01-31').get_data(as_text=True)
        assert 'No fill-ups match these filters.' in body
        assert 'No fuel logs' not in body

    def test_malformed_dates_are_ignored(self, auth_client, logs):
        resp = auth_client.get('/fuel/?from=yesterday&to=2026-13-40')
        assert resp.status_code == 200
        assert '>3<' in self._totals(resp.get_data(as_text=True))


class TestSparePartsCategory:
    def test_category_is_offered_and_saved(self, auth_client, sample_vehicle):
        assert ('parts', 'Spare Parts') in [(k, str(v)) for k, v in EXPENSE_CATEGORIES]
        assert 'value="parts"' in auth_client.get('/expenses/new').get_data(as_text=True)
        auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id), 'date': '2026-12-01', 'category': 'parts',
            'description': 'Brake pads', 'cost': '80'})
        assert Expense.query.one().category == 'parts'


class TestHvo100Grade:
    def test_grade_belongs_to_diesel_only(self):
        assert clean_fuel_grade('hvo100', None, 'diesel') == 'hvo100'
        assert clean_fuel_grade('hvo100', None, 'petrol') is None

    def test_fill_up_is_priced_in_its_own_series(self, auth_client, test_user):
        diesel = _vehicle(test_user, 'Diesel Car', 'diesel')
        station = FuelStation(user_id=test_user.id, name='Forecourt', postcode='SW1A 1AA')
        db.session.add(station)
        db.session.commit()
        resp = auth_client.post('/fuel/new', data={
            'vehicle_id': str(diesel.id), 'date': '2026-12-01', 'odometer': '15000',
            'volume': '40', 'price_per_unit': '1.80', 'is_full_tank': 'on',
            'fuel_grade': 'hvo100', 'station_id': str(station.id)})
        assert resp.status_code == 302
        log = FuelLog.query.one()
        assert log.fuel_grade == 'hvo100'
        assert log.effective_fuel_type == 'diesel'
        assert FuelPriceHistory.query.one().fuel_type == 'diesel_hvo100'
        assert 'Diesel · HVO100' in auth_client.get('/fuel/').get_data(as_text=True)

    def test_series_label(self, app):
        with app.test_request_context():
            assert str(fuel_type_label('diesel_hvo100')) == 'HVO100 (renewable diesel)'


class TestFuelListReturnContext:
    def test_edit_links_and_form_keep_filters_and_row(self, auth_client, test_user, sample_vehicle):
        from html import unescape
        from urllib.parse import parse_qs, urlsplit
        import re

        log = _fill_up(test_user, sample_vehicle, date(2026, 12, 1), 40, 60)
        list_url = f'/fuel/?vehicle={sample_vehicle.id}&from=2026-12-01&to=2026-12-31'
        body = auth_client.get(list_url).get_data(as_text=True)
        href = unescape(re.search(r'href="([^"]*/fuel/\d+/edit\?[^"]+)"', body)[1])
        target = parse_qs(urlsplit(href).query)['next'][0]
        assert parse_qs(urlsplit(target).query) == parse_qs(urlsplit(list_url).query)
        assert urlsplit(target).fragment == f'fuel-log-{log.id}'
        form = auth_client.get(href).get_data(as_text=True)
        assert f'name="next" value="{target.replace("&", "&amp;")}"' in form
        assert form.count(f'href="{target.replace("&", "&amp;")}"') == 2  # Back and Cancel
        response = auth_client.post(href, data={'next': target, 'odometer': '1600',
                                              'volume': '40', 'total_cost': '62'})
        assert response.location == target
        assert db.session.get(FuelLog, log.id).total_cost == 62

    def test_invalid_edit_keeps_return_context(self, auth_client, test_user, sample_vehicle):
        log = _fill_up(test_user, sample_vehicle, date(2026, 12, 1), 40, 60)
        target = f'/fuel/?vehicle={sample_vehicle.id}#fuel-log-{log.id}'
        response = auth_client.post(f'/fuel/{log.id}/edit', data={
            'next': target, 'odometer': '-1', 'volume': '40', 'total_cost': '60'})
        from urllib.parse import parse_qs, urlsplit
        assert parse_qs(urlsplit(response.location).query)['next'] == [target]
        assert db.session.get(FuelLog, log.id).total_cost == 60

    @pytest.mark.parametrize('target', ['https://evil.example/fuel/', '//evil.example/fuel/',
                                       'javascript:alert(1)', '/auth/logout', 'http://[bad'])
    def test_return_target_is_restricted_to_fuel_list(self, auth_client, test_user,
                                                     sample_vehicle, target):
        log = _fill_up(test_user, sample_vehicle, date(2026, 12, 1), 40, 60)
        response = auth_client.post(f'/fuel/{log.id}/edit', data={
            'next': target, 'odometer': '1600', 'volume': '40', 'total_cost': '60'})
        assert response.location == '/fuel/'

    def test_charging_edit_returns_to_filtered_fuel_list(self, auth_client, test_user):
        vehicle = _vehicle(test_user, 'Electric', 'electric')
        session = ChargingSession(vehicle_id=vehicle.id, user_id=test_user.id,
                                  date=date(2026, 12, 1), kwh_added=20)
        db.session.add(session)
        db.session.commit()
        target = f'/fuel/?vehicle={vehicle.id}#charging-session-{session.id}'
        from urllib.parse import urlencode
        form = auth_client.get(f'/charging/{session.id}/edit?' + urlencode({'next': target}))
        assert 'name="next"' in form.get_data(as_text=True)
        assert 'Back to fuel logs' in form.get_data(as_text=True)
        assert 'Back to charging sessions' in auth_client.get(
            f'/charging/{session.id}/edit').get_data(as_text=True)
        response = auth_client.post(f'/charging/{session.id}/edit', data={
            'next': target, 'date': '2026-12-01', 'kwh_added': '25'})
        assert response.location == target
        assert db.session.get(ChargingSession, session.id).kwh_added == 25
