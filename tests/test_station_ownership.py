"""Fuel stations may be changed only by the account that added them.

Stations are visible to every account by design, so the routes that act on one
by id have to check ownership themselves. Without the check any signed-in
editor can rename, favourite or delete another user's stations.
"""
import pytest

from app import db
from app.models import FuelStation, User
from app.services.uk_fuel_prices import UKFuelPriceService


@pytest.fixture
def station(app, test_user):
    station = FuelStation(user_id=test_user.id, name='Shell Station', brand='Shell')
    db.session.add(station)
    db.session.commit()
    return station


@pytest.fixture
def other_user(app):
    user = User(username='otheruser', email='other@example.com', distance_unit='mi', currency='GBP')
    user.set_password('OtherPass123!')
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def other_client(client, other_user):
    client.post('/auth/login', data={'username': 'otheruser', 'password': 'OtherPass123!'},
                follow_redirects=True)
    return client


def test_edit_of_another_users_station_is_refused(other_client, station):
    resp = other_client.post(f'/stations/{station.id}/edit',
                             data={'name': 'Renamed by someone else'})
    assert resp.status_code == 403
    assert db.session.get(FuelStation, station.id).name == 'Shell Station'


def test_delete_of_another_users_station_is_refused(other_client, station):
    resp = other_client.post(f'/stations/{station.id}/delete')
    assert resp.status_code == 403
    assert db.session.get(FuelStation, station.id) is not None


def test_favourite_of_another_users_station_is_refused(other_client, station):
    resp = other_client.post(f'/stations/{station.id}/favorite')
    assert resp.status_code == 403
    assert db.session.get(FuelStation, station.id).is_favorite is False


def test_uk_price_refresh_of_another_users_station_is_refused(other_client, station):
    resp = other_client.post(f'/stations/{station.id}/uk-prices/refresh')
    assert resp.status_code == 403


def test_owner_can_still_edit_their_station(auth_client, station):
    resp = auth_client.post(f'/stations/{station.id}/edit', data={'name': 'Shell Station North'})
    assert resp.status_code == 302
    assert db.session.get(FuelStation, station.id).name == 'Shell Station North'


def test_owner_can_still_delete_their_station(auth_client, station):
    resp = auth_client.post(f'/stations/{station.id}/delete')
    assert resp.status_code == 302
    assert db.session.get(FuelStation, station.id) is None


def test_admin_can_edit_another_users_station(admin_client, station):
    resp = admin_client.post(f'/stations/{station.id}/edit', data={'name': 'Set by admin'})
    assert resp.status_code == 302
    assert db.session.get(FuelStation, station.id).name == 'Set by admin'


def _fake_refresh(monkeypatch, seen):
    monkeypatch.setattr(UKFuelPriceService, 'is_enabled', classmethod(lambda cls: True))

    def refresh(stations=None, timeout=None):
        seen['stations'] = None if stations is None else sorted(s.id for s in stations)
        return {'matched': 0, 'unmatched': 0, 'skipped': 0, 'prices': 0,
                'errors': [], 'source_available': True}

    monkeypatch.setattr(UKFuelPriceService, 'refresh_prices',
                        classmethod(lambda cls, stations=None, timeout=None: refresh(stations, timeout)))


def test_bulk_uk_price_refresh_only_touches_the_callers_stations(other_client, other_user, station, monkeypatch):
    mine = FuelStation(user_id=other_user.id, name='Mine')
    db.session.add(mine)
    db.session.commit()

    seen = {}
    _fake_refresh(monkeypatch, seen)
    resp = other_client.post('/stations/uk-prices/refresh')

    assert resp.status_code == 302
    assert seen['stations'] == [mine.id]


def test_bulk_uk_price_refresh_still_covers_every_station_for_an_admin(admin_client, station, monkeypatch):
    seen = {}
    _fake_refresh(monkeypatch, seen)
    resp = admin_client.post('/stations/uk-prices/refresh')

    assert resp.status_code == 302
    assert seen['stations'] is None


def _controls(client, station, monkeypatch):
    """Which of a station's change controls the shared pages offer."""
    monkeypatch.setattr(UKFuelPriceService, 'is_enabled', classmethod(lambda cls: True))
    index = client.get('/stations/')
    prices = client.get(f'/stations/{station.id}/prices')
    assert index.status_code == prices.status_code == 200
    index, prices = index.get_data(as_text=True), prices.get_data(as_text=True)
    assert station.name in index
    return {
        'favourite': f'toggleFavorite({station.id})' in index,
        'edit': f'/stations/{station.id}/edit' in index,
        'refresh': f'/stations/{station.id}/uk-prices/refresh' in prices,
    }


def test_controls_are_hidden_from_other_accounts(other_client, station, monkeypatch):
    assert not any(_controls(other_client, station, monkeypatch).values())


def test_favourite_star_is_still_shown_to_other_accounts(other_client, station):
    assert 'text-yellow-400' not in other_client.get('/stations/').get_data(as_text=True)
    station.is_favorite = True
    db.session.commit()
    page = other_client.get('/stations/').get_data(as_text=True)
    assert 'text-yellow-400' in page
    assert f'toggleFavorite({station.id})' not in page


def test_controls_are_shown_to_the_owner(auth_client, station, monkeypatch):
    assert all(_controls(auth_client, station, monkeypatch).values())


def test_controls_are_shown_to_an_admin(admin_client, station, monkeypatch):
    assert all(_controls(admin_client, station, monkeypatch).values())


def test_controls_are_hidden_from_an_owner_who_may_no_longer_write(auth_client, test_user, station, monkeypatch):
    test_user.role = 'viewer'
    db.session.commit()
    assert not any(_controls(auth_client, station, monkeypatch).values())
