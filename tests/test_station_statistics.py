"""Your fill-up totals at a fuel station, overall or for a period (#447)."""
import pytest

from app import db
from app.models import FuelStation, User, Vehicle


@pytest.fixture
def station(app, test_user):
    station = FuelStation(user_id=test_user.id, name='Riverside Services', brand='Shell')
    db.session.add(station)
    db.session.commit()
    return station


def _fill(client, vehicle, station, day, volume, price, total=None, odometer=None):
    data = {'vehicle_id': str(vehicle.id), 'date': day, 'odometer': str(odometer or 10000 + int(volume * 10)),
            'volume': str(volume), 'price_per_unit': str(price), 'is_full_tank': 'on'}
    if station is not None:
        data['station_id'] = str(station.id)
        data['station'] = station.name
    if total is not None:
        data['total_cost'] = str(total)
    assert client.post('/fuel/new', data=data).status_code == 302


def _stats_text(client, station, query=''):
    body = client.get(f'/stations/{station.id}/prices{query}').get_data(as_text=True)
    return body.split('id="fill-up-totals"')[1].split('</section>')[0]


def test_totals_for_fill_ups_at_the_station(auth_client, sample_vehicle, station):
    _fill(auth_client, sample_vehicle, station, '2026-09-01', 40, 1.50, odometer=10000)
    _fill(auth_client, sample_vehicle, station, '2026-10-01', 35, 1.60, odometer=10500)
    section = _stats_text(auth_client, station)
    assert '>2<' in section                      # fill-ups
    assert '75.0 L' in section                   # total volume
    assert '116.00 GBP' in section               # 60.00 + 56.00
    assert '1.547 GBP/L' in section              # 116 / 75
    assert '01/09/2026' in section and '01/10/2026' in section


def test_discounts_lower_the_average_price_paid(auth_client, sample_vehicle, station):
    # A 1.60 pump price with 1.00 knocked off the total: paid 55.00 for 35 L.
    _fill(auth_client, sample_vehicle, station, '2026-10-01', 35, 1.60, total=55.00)
    assert '1.571 GBP/L' in _stats_text(auth_client, station)


def test_date_range_narrows_the_totals(auth_client, sample_vehicle, station):
    _fill(auth_client, sample_vehicle, station, '2026-09-01', 40, 1.50, odometer=10000)
    _fill(auth_client, sample_vehicle, station, '2026-10-01', 35, 1.60, odometer=10500)
    section = _stats_text(auth_client, station, '?from=2026-09-15&to=2026-12-31')
    assert '35.0 L' in section and '56.00 GBP' in section
    assert 'value="2026-09-15"' in section
    assert 'All time' in section
    # Reversed bounds are swapped rather than giving an empty period.
    assert '35.0 L' in _stats_text(auth_client, station, '?from=2026-12-31&to=2026-09-15')


def test_empty_period_and_malformed_dates(auth_client, sample_vehicle, station):
    _fill(auth_client, sample_vehicle, station, '2026-09-01', 40, 1.50)
    assert 'No fill-ups at this station in this period.' in _stats_text(
        auth_client, station, '?from=2027-01-01')
    # A malformed date is ignored, leaving the all-time totals.
    assert '40.0 L' in _stats_text(auth_client, station, '?from=not-a-date')


def test_only_fill_ups_saved_with_the_station_count(auth_client, sample_vehicle, station):
    _fill(auth_client, sample_vehicle, None, '2026-09-01', 40, 1.50)
    assert 'No fill-ups saved with this station selected yet.' in _stats_text(auth_client, station)


def test_other_peoples_fill_ups_are_not_counted(app, client, sample_vehicle, station):
    other = User(username='neighbour', email='neighbour@example.com')
    other.set_password('OtherPass123!')
    db.session.add(other)
    db.session.commit()
    their_car = Vehicle(owner_id=other.id, name='Their car', vehicle_type='car', fuel_type='petrol')
    db.session.add(their_car)
    db.session.commit()
    client.post('/auth/login', data={'username': 'neighbour', 'password': 'OtherPass123!'})
    _fill(client, their_car, station, '2026-09-01', 50, 1.50)
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': 'testuser', 'password': 'TestPass123!'})
    _fill(client, sample_vehicle, station, '2026-09-02', 40, 1.50)
    section = _stats_text(client, station)
    assert '40.0 L' in section and '50.0 L' not in section and '90.0 L' not in section


def test_shared_vehicle_fill_ups_count_for_both_users(app, client, sample_vehicle, station, test_user):
    other = User(username='partner', email='partner@example.com')
    other.set_password('OtherPass123!')
    db.session.add(other)
    db.session.commit()
    sample_vehicle.shared_users.append(other)
    db.session.commit()
    client.post('/auth/login', data={'username': 'partner', 'password': 'OtherPass123!'})
    _fill(client, sample_vehicle, station, '2026-09-01', 30, 1.50)
    assert '30.0 L' in _stats_text(client, station)
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': 'testuser', 'password': 'TestPass123!'})
    assert '30.0 L' in _stats_text(client, station)
