"""Per-session consumption estimated from state of charge (#420)."""
from datetime import date, time

import pytest

from app import db
from app.models import Vehicle, ChargingSession


@pytest.fixture
def ev(app, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Ioniq', vehicle_type='car',
                      fuel_type='electric', odometer_unit='km', battery_capacity=60.0)
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _add(test_user, ev, day, **kwargs):
    charge = ChargingSession(vehicle_id=ev.id, user_id=test_user.id, date=day, **kwargs)
    db.session.add(charge)
    db.session.commit()
    return charge


def _pair(test_user, ev, **second):
    first = _add(test_user, ev, date(2026, 5, 1), odometer=1000, start_soc=20, end_soc=80)
    values = dict(odometer=1200, start_soc=30, end_soc=80)
    values.update(second)
    return first, _add(test_user, ev, date(2026, 5, 5), **values)


class TestSocEstimate:
    def test_estimate_from_soc_drop(self, app, test_user, ev):
        first, second = _pair(test_user, ev)
        estimates = ev.get_charging_soc_estimates()
        assert first.id not in estimates
        estimate = estimates[second.id]
        # 80% -> 30% of 60 kWh = 30 kWh over 200 km
        assert estimate['distance'] == 200
        assert estimate['kwh_used'] == pytest.approx(30.0)
        assert estimate['consumption'] == pytest.approx(15.0)
        assert estimate['unit'] == 'km'

    def test_converts_to_requested_unit(self, app, test_user, ev):
        _, second = _pair(test_user, ev)
        estimate = ev.get_charging_soc_estimates('mi')[second.id]
        assert estimate['unit'] == 'mi'
        assert estimate['distance'] == pytest.approx(200 * 0.621371)
        assert estimate['consumption'] == pytest.approx(30.0 / (200 * 0.621371) * 100)

    def test_vehicle_in_miles_uses_miles(self, app, test_user, ev):
        ev.odometer_unit = 'mi'
        db.session.commit()
        _, second = _pair(test_user, ev)
        estimate = ev.get_charging_soc_estimates()[second.id]
        assert estimate['unit'] == 'mi'
        assert estimate['consumption'] == pytest.approx(15.0)

    def test_needs_battery_capacity(self, app, test_user, ev):
        ev.battery_capacity = None
        db.session.commit()
        _pair(test_user, ev)
        assert ev.get_charging_soc_estimates() == {}

    @pytest.mark.parametrize('second', [
        {'start_soc': None},
        {'odometer': None},
        {'start_soc': 80},   # SoC did not fall
        {'start_soc': 90},   # SoC rose
        {'odometer': 1000},  # no distance
        {'odometer': 900},   # reading went backwards
        {'is_missed': True},  # an unrecorded charge in between
    ])
    def test_skipped_when_unusable(self, app, test_user, ev, second):
        _, current = _pair(test_user, ev, **second)
        assert current.id not in ev.get_charging_soc_estimates()

    def test_needs_previous_end_soc(self, app, test_user, ev):
        _add(test_user, ev, date(2026, 5, 1), odometer=1000)
        current = _add(test_user, ev, date(2026, 5, 5), odometer=1200, start_soc=30)
        assert current.id not in ev.get_charging_soc_estimates()

    def test_uses_immediate_predecessor_by_time(self, app, test_user, ev):
        day = date(2026, 5, 1)
        # Entered out of order: the 18:00 session follows the 08:00 one.
        evening = _add(test_user, ev, day, start_time=time(18, 0), odometer=1100,
                       start_soc=50, end_soc=90)
        morning = _add(test_user, ev, day, start_time=time(8, 0), odometer=1000,
                       start_soc=20, end_soc=70)
        estimates = ev.get_charging_soc_estimates()
        assert morning.id not in estimates
        assert estimates[evening.id]['kwh_used'] == pytest.approx(12.0)  # 70% -> 50%
        assert estimates[evening.id]['distance'] == 100

    def test_ambiguous_day_skipped(self, app, test_user, ev):
        day = date(2026, 5, 1)
        _add(test_user, ev, day, start_time=time(8, 0), odometer=1000, end_soc=80)
        current = _add(test_user, ev, day, odometer=1100, start_soc=60, end_soc=90)
        assert current.id not in ev.get_charging_soc_estimates()

    def test_other_vehicles_sessions_ignored(self, app, test_user, ev):
        other = Vehicle(owner_id=test_user.id, name='Other', vehicle_type='car',
                        fuel_type='electric', odometer_unit='km', battery_capacity=60.0)
        db.session.add(other)
        db.session.commit()
        _add(test_user, other, date(2026, 5, 1), odometer=1000, end_soc=80)
        current = _add(test_user, ev, date(2026, 5, 5), odometer=1200, start_soc=30)
        assert ev.get_charging_soc_estimates() == {}
        assert current.id not in other.get_charging_soc_estimates()


class TestSocEstimateDisplay:
    def test_history_shows_labelled_estimate(self, auth_client, test_user, ev):
        _pair(test_user, ev)
        html = auth_client.get('/charging/').get_data(as_text=True)
        assert 'Estimate since last charge: 200.0 km, ~30.0 kWh used, ~15.0 kWh/100 km' in html

    def test_history_without_capacity_has_no_estimate(self, auth_client, test_user, ev):
        ev.battery_capacity = None
        db.session.commit()
        _pair(test_user, ev)
        html = auth_client.get('/charging/').get_data(as_text=True)
        assert 'Estimate since last charge' not in html


class TestBatteryCapacityField:
    def _form(self, **extra):
        data = {'name': 'Kona', 'vehicle_type': 'car', 'fuel_type': 'electric'}
        data.update(extra)
        return data

    def test_vehicle_form_labels_usable_capacity(self, auth_client, ev):
        html = auth_client.get(f'/vehicles/{ev.id}/edit').get_data(as_text=True)
        assert 'Usable battery capacity (kWh)' in html
        assert 'name="battery_capacity"' in html
        assert 'value="60.0"' in html

    def test_create_saves_capacity(self, auth_client):
        auth_client.post('/vehicles/new', data=self._form(battery_capacity='64.8'))
        assert Vehicle.query.filter_by(name='Kona').one().battery_capacity == 64.8

    def test_edit_updates_and_clears_capacity(self, auth_client, ev):
        auth_client.post(f'/vehicles/{ev.id}/edit', data=self._form(battery_capacity='58'))
        db.session.refresh(ev)
        assert ev.battery_capacity == 58.0
        auth_client.post(f'/vehicles/{ev.id}/edit', data=self._form(battery_capacity=''))
        db.session.refresh(ev)
        assert ev.battery_capacity is None

    @pytest.mark.parametrize('raw', ['-5', '0', 'abc'])
    def test_nonsense_capacity_ignored(self, auth_client, raw):
        auth_client.post('/vehicles/new', data=self._form(battery_capacity=raw))
        assert Vehicle.query.filter_by(name='Kona').one().battery_capacity is None

    def test_api_round_trips_capacity(self, client, api_headers, ev):
        resp = client.patch(f'/api/v1/vehicles/{ev.id}', json={'battery_capacity': 77.4},
                            headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['battery_capacity'] == 77.4


class TestSocEstimateRejectsNonsense:
    """SoC outside 0-100 (unchecked by the API and CSV import) is skipped."""

    @pytest.mark.parametrize('first_end, second_start', [(150, 30), (80, -10)])
    def test_out_of_range_soc_skipped(self, app, test_user, ev, first_end, second_start):
        _add(test_user, ev, date(2026, 5, 1), odometer=1000, end_soc=first_end)
        current = _add(test_user, ev, date(2026, 5, 5), odometer=1200, start_soc=second_start)
        assert current.id not in ev.get_charging_soc_estimates()

    @pytest.mark.parametrize('value', [-5, 'abc', 'inf', 5000])
    def test_api_rejects_bad_capacity(self, client, api_headers, ev, value):
        resp = client.patch(f'/api/v1/vehicles/{ev.id}', json={'battery_capacity': value},
                            headers=api_headers)
        assert resp.status_code == 400
        db.session.refresh(ev)
        assert ev.battery_capacity == 60.0

    def test_api_create_rejects_bad_capacity(self, client, api_headers):
        resp = client.post('/api/v1/vehicles', json={
            'name': 'Bad EV', 'vehicle_type': 'car', 'fuel_type': 'electric',
            'battery_capacity': 'lots'}, headers=api_headers)
        assert resp.status_code == 400
        assert Vehicle.query.filter_by(name='Bad EV').first() is None

    def test_api_create_accepts_capacity(self, client, api_headers):
        resp = client.post('/api/v1/vehicles', json={
            'name': 'Good EV', 'vehicle_type': 'car', 'fuel_type': 'electric',
            'battery_capacity': '64.5'}, headers=api_headers)
        assert resp.status_code == 201
        assert resp.get_json()['battery_capacity'] == 64.5

    def test_api_null_clears_capacity(self, client, api_headers, ev):
        resp = client.patch(f'/api/v1/vehicles/{ev.id}', json={'battery_capacity': None},
                            headers=api_headers)
        assert resp.status_code == 200
        db.session.refresh(ev)
        assert ev.battery_capacity is None


class TestSocEstimateHours:
    def test_hours_tracked_vehicle_not_converted(self, app, test_user, ev):
        ev.tracking_unit = 'hours'
        db.session.commit()
        _, second = _pair(test_user, ev, odometer=1010)
        estimate = ev.get_charging_soc_estimates('mi')[second.id]
        assert estimate['unit'] == 'h'
        assert estimate['distance'] == 10
        assert estimate['consumption'] == pytest.approx(300.0)
