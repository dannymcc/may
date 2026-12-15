"""Duplicating a charging session into a new one (#382)."""
import re
from datetime import date, time

import pytest

from app import db
from app.models import User, Vehicle, ChargingSession


@pytest.fixture
def ev(app, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Taycan', vehicle_type='car',
                      fuel_type='electric', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


@pytest.fixture
def second_ev(app, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Second EV', vehicle_type='car',
                      fuel_type='electric', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


@pytest.fixture
def source(app, test_user, second_ev, ev):
    charge = ChargingSession(
        vehicle_id=second_ev.id, user_id=test_user.id, date=date(2026, 3, 4),
        start_time=time(7, 15), end_time=time(8, 45), odometer=12345.0,
        kwh_added=33.3, start_soc=21, end_soc=88, cost_per_kwh=0.123,
        total_cost=4.1, charger_type='dcfc', location='Motorway Services',
        network='Gridserve', notes='Queue at the charger', is_partial=True, is_missed=True)
    db.session.add(charge)
    db.session.commit()
    return charge


def _value(html, field):
    match = re.search(rf'<input [^>]*name="{field}"[^>]*>', html, re.S)
    found = re.search(r'value="([^"]*)"', match.group(0))
    return found.group(1) if found else None


class TestDuplicate:
    def test_prefills_where_and_how(self, auth_client, source, second_ev):
        html = auth_client.get(f'/charging/new?duplicate={source.id}').get_data(as_text=True)
        assert _value(html, 'location') == 'Motorway Services'
        assert _value(html, 'network') == 'Gridserve'
        assert _value(html, 'cost_per_kwh') == '0.123'
        assert re.search(r'<option value="dcfc"\s+selected', html)
        assert re.search(rf'<option value="{second_ev.id}"\s+selected', html)
        assert 'Copied from the charging session on' in html

    def test_clears_readings_times_and_date(self, auth_client, source):
        html = auth_client.get(f'/charging/new?duplicate={source.id}').get_data(as_text=True)
        # A blank date picks up today via data-default-today
        for field in ('date', 'odometer', 'kwh_added', 'start_soc', 'end_soc',
                      'start_time', 'end_time', 'total_cost'):
            assert _value(html, field) == '', field
        assert 'Queue at the charger' not in html
        assert not re.search(r'name="is_partial"[^>]*checked', html)
        assert not re.search(r'name="is_missed"[^>]*checked', html)
        assert 'Log Charging Session' in html

    def test_saving_creates_a_new_session(self, auth_client, source, second_ev):
        auth_client.post(f'/charging/new?duplicate={source.id}', data={
            'vehicle_id': second_ev.id, 'date': '2026-03-10', 'kwh_added': '20',
            'cost_per_kwh': '0.123', 'location': 'Motorway Services',
            'network': 'Gridserve', 'charger_type': 'dcfc'})
        assert ChargingSession.query.count() == 2
        db.session.refresh(source)
        assert source.kwh_added == 33.3
        copy = ChargingSession.query.filter(ChargingSession.id != source.id).one()
        assert copy.date == date(2026, 3, 10)
        assert copy.total_cost == 2.46

    def test_unknown_session_is_404(self, auth_client, ev):
        assert auth_client.get('/charging/new?duplicate=99999').status_code == 404

    def test_other_users_session_denied(self, auth_client, ev):
        stranger = User(username='dup-outsider', email='dup-outsider@example.com')
        stranger.set_password('TestPass123!')
        db.session.add(stranger)
        db.session.flush()
        private = Vehicle(owner_id=stranger.id, name='Private EV', vehicle_type='car',
                          fuel_type='electric')
        db.session.add(private)
        db.session.flush()
        charge = ChargingSession(vehicle_id=private.id, user_id=stranger.id,
                                 date=date(2026, 1, 1), location='Secret garage')
        db.session.add(charge)
        db.session.commit()
        resp = auth_client.get(f'/charging/new?duplicate={charge.id}')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/charging/')
        follow = auth_client.get(f'/charging/new?duplicate={charge.id}', follow_redirects=True)
        assert 'Secret garage' not in follow.get_data(as_text=True)

    def test_history_links_to_duplicate(self, auth_client, source):
        html = auth_client.get('/charging/').get_data(as_text=True)
        assert f'/charging/new?duplicate={source.id}' in html
        html = auth_client.get('/fuel/').get_data(as_text=True)
        assert f'/charging/new?duplicate={source.id}' in html

    def test_edit_form_unaffected(self, auth_client, source):
        html = auth_client.get(f'/charging/{source.id}/edit').get_data(as_text=True)
        assert _value(html, 'odometer') == '12345.0'
        assert 'Copied from the charging session on' not in html


class TestDuplicateAccess:
    def test_read_only_garage_session_denied(self, auth_client, test_user, ev):
        from app.models import Garage, GarageMember
        owner = User(username='dup-garage-owner', email='dup-garage-owner@example.com')
        owner.set_password('TestPass123!')
        db.session.add(owner)
        db.session.flush()
        garage = Garage(owner_id=owner.id, name='Read-only garage')
        db.session.add(garage)
        db.session.flush()
        db.session.add(GarageMember(garage_id=garage.id, user_id=test_user.id, role='viewer'))
        shared = Vehicle(owner_id=owner.id, name='Viewed EV', vehicle_type='car',
                         fuel_type='electric', garage_id=garage.id)
        db.session.add(shared)
        db.session.flush()
        charge = ChargingSession(vehicle_id=shared.id, user_id=owner.id,
                                 date=date(2026, 1, 1), location='Viewed spot')
        db.session.add(charge)
        db.session.commit()
        resp = auth_client.get(f'/charging/new?duplicate={charge.id}')
        assert resp.status_code == 302
        html = auth_client.get('/charging/').get_data(as_text=True)
        assert f'/charging/new?duplicate={charge.id}' not in html

    def test_duplicate_get_changes_nothing(self, auth_client, source):
        before = ChargingSession.query.count()
        assert auth_client.get(f'/charging/new?duplicate={source.id}').status_code == 200
        assert ChargingSession.query.count() == before
