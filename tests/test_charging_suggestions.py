"""Charging form suggestions from the user's own history (#420, #382)."""
import re
from datetime import date

import pytest

from app import db
from app.models import User, Vehicle, ChargingSession


@pytest.fixture
def ev(app, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Zoe', vehicle_type='car',
                      fuel_type='electric', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


@pytest.fixture
def stranger_ev(app):
    stranger = User(username='charging-outsider', email='charging-outsider@example.com')
    stranger.set_password('TestPass123!')
    db.session.add(stranger)
    db.session.flush()
    vehicle = Vehicle(owner_id=stranger.id, name='Private EV', vehicle_type='car',
                      fuel_type='electric')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _add(vehicle, day=date(2026, 5, 1), **kwargs):
    charge = ChargingSession(vehicle_id=vehicle.id, user_id=vehicle.owner_id, date=day, **kwargs)
    db.session.add(charge)
    db.session.commit()
    return charge


def _datalist(html, list_id):
    match = re.search(rf'<datalist id="{list_id}">(.*?)</datalist>', html, re.S)
    return re.findall(r'<option value="([^"]*)">', match.group(1)) if match else []


class TestNetworkSuggestions:
    def test_new_form_suggests_own_networks(self, auth_client, ev, stranger_ev):
        _add(ev, network='Ionity')
        _add(ev, network='Ionity')
        _add(ev, network='BP Pulse')
        _add(ev, network='')
        _add(stranger_ev, network='Secret Network')
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert 'list="network-suggestions"' in html
        assert _datalist(html, 'network-suggestions') == ['BP Pulse', 'Ionity']

    def test_edit_form_suggests_networks(self, auth_client, ev):
        charge = _add(ev, network='Ionity')
        html = auth_client.get(f'/charging/{charge.id}/edit').get_data(as_text=True)
        assert _datalist(html, 'network-suggestions') == ['Ionity']

    def test_new_network_still_accepted(self, auth_client, ev):
        _add(ev, network='Ionity')
        auth_client.post('/charging/new', data={
            'vehicle_id': ev.id, 'date': '2026-05-02', 'network': 'Brand New Net'})
        assert ChargingSession.query.filter_by(network='Brand New Net').count() == 1

    def test_no_datalist_without_history(self, auth_client, ev):
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert '<datalist id="network-suggestions">' not in html


def _location_defaults(html):
    import json
    match = re.search(r'const locationDefaults = (.*?);\n', html)
    return json.loads(match.group(1))


class TestLocationSuggestions:
    def test_suggests_own_locations_once(self, auth_client, ev, stranger_ev):
        _add(ev, location='Home')
        _add(ev, location='home ')
        _add(ev, location='Office car park')
        _add(stranger_ev, location='Stranger driveway')
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert 'list="location-suggestions"' in html
        locations = _datalist(html, 'location-suggestions')
        assert len(locations) == 2
        assert locations[0].lower() == 'home'
        assert locations[1] == 'Office car park'
        assert 'stranger driveway' not in _location_defaults(html)

    def test_defaults_come_from_most_recent_session(self, auth_client, ev):
        _add(ev, date(2026, 1, 1), location='Work', network='Old Net',
             charger_type='level2', cost_per_kwh=0.30)
        _add(ev, date(2026, 3, 1), location='Work', network='Pod Point',
             charger_type='dcfc', cost_per_kwh=0.45)
        _add(ev, date(2026, 2, 1), location='Work', network='Middle Net')
        defaults = _location_defaults(auth_client.get('/charging/new').get_data(as_text=True))
        assert defaults['work'] == {'network': 'Pod Point', 'charger_type': 'dcfc',
                                    'cost_per_kwh': 0.45}

    def test_missing_fields_fall_back_to_earlier_sessions(self, auth_client, ev):
        _add(ev, date(2026, 1, 1), location='Home', network='Octopus',
             charger_type='home', cost_per_kwh=0.07)
        _add(ev, date(2026, 3, 1), location='Home', cost_per_kwh=0.09)
        defaults = _location_defaults(auth_client.get('/charging/new').get_data(as_text=True))
        assert defaults['home'] == {'network': 'Octopus', 'charger_type': 'home',
                                    'cost_per_kwh': 0.09}

    def test_unknown_charger_type_not_prefilled(self, auth_client, ev):
        _add(ev, location='Odd', charger_type='tessie-import-thing')
        defaults = _location_defaults(auth_client.get('/charging/new').get_data(as_text=True))
        assert defaults['odd'] == {}

    def test_form_only_fills_empty_fields(self, auth_client, ev):
        _add(ev, location='Home', network='Octopus')
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert "addEventListener('change', applyLocationDefaults)" in html
        for field in ('network', 'chargerType', 'price'):
            assert f'!{field}.value' in html

    def test_no_history_gives_empty_defaults(self, auth_client, ev):
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert _location_defaults(html) == {}
        assert '<datalist id="location-suggestions">' not in html


class TestSuggestionRobustness:
    @pytest.mark.parametrize('price', [float('inf'), float('nan'), -1.0])
    def test_unusable_price_not_prefilled(self, auth_client, ev, price):
        _add(ev, location='Weird', network='Net', cost_per_kwh=price)
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert _location_defaults(html)['weird'] == {'network': 'Net'}

    def test_read_only_garage_vehicle_not_suggested(self, auth_client, test_user, ev):
        from app.models import Garage, GarageMember
        owner = User(username='garage-owner-sugg', email='garage-owner-sugg@example.com')
        owner.set_password('TestPass123!')
        db.session.add(owner)
        db.session.flush()
        garage = Garage(owner_id=owner.id, name='Shared garage')
        db.session.add(garage)
        db.session.flush()
        db.session.add(GarageMember(garage_id=garage.id, user_id=test_user.id, role='viewer'))
        shared = Vehicle(owner_id=owner.id, name='Shared EV', vehicle_type='car',
                         fuel_type='electric', garage_id=garage.id)
        db.session.add(shared)
        db.session.commit()
        _add(shared, location='Owner only spot', network='Owner Net')
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert 'Owner only spot' not in html
        assert 'Owner Net' not in html
