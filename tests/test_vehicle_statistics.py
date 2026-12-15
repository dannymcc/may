"""The vehicle Statistics page and the period figures behind it."""

from datetime import date

import pytest

from app import db
from app.models import ChargingSession, Expense, FuelLog, User, Vehicle
from app.vehicle_statistics import ReadingTimeline, build_statistics, resolve_period, summary

TODAY = date(2025, 6, 30)


def _fill(vehicle, user, day, odometer, volume, cost, full=True, missed=False, station='Shell'):
    log = FuelLog(vehicle_id=vehicle.id, user_id=user.id, date=day, odometer=odometer,
                  volume=volume, total_cost=cost, price_per_unit=round(cost / volume, 3),
                  is_full_tank=full, is_missed=missed, station=station)
    db.session.add(log)
    return log


@pytest.fixture
def labels(app):
    """Cost labels are translated, which needs a request to pick the locale."""
    with app.test_request_context():
        yield


@pytest.fixture
def history(app, test_user, sample_vehicle):
    """Four fills a month apart in 2025 plus one in late 2024, and two expenses."""
    test_user.consumption_unit = 'L/100km'
    test_user.volume_unit = 'L'
    _fill(sample_vehicle, test_user, date(2024, 12, 20), 9500, 30, 45)
    _fill(sample_vehicle, test_user, date(2025, 1, 10), 10000, 40, 60)
    _fill(sample_vehicle, test_user, date(2025, 2, 10), 10500, 35, 56, station='BP')
    _fill(sample_vehicle, test_user, date(2025, 3, 10), 11000, 20, 32, full=False)
    _fill(sample_vehicle, test_user, date(2025, 4, 10), 11500, 25, 40)
    db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id, date=date(2025, 2, 1),
                           category='maintenance', description='Service', cost=200))
    db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id, date=date(2025, 5, 1),
                           category='parking', description='Car park', cost=10))
    db.session.commit()
    return sample_vehicle


def test_resolve_period_variants():
    first = date(2023, 7, 19)
    assert resolve_period({}, first, TODAY).start == first
    assert resolve_period({'period': '12m'}, first, TODAY).start == date(2024, 6, 30)
    ytd = resolve_period({'period': 'ytd'}, first, TODAY)
    assert (ytd.start, ytd.end) == (date(2025, 1, 1), TODAY)
    year = resolve_period({'period': '2024'}, first, TODAY)
    assert (year.start, year.end, year.days) == (date(2024, 1, 1), date(2024, 12, 31), 366)
    custom = resolve_period({'period': 'custom', 'from': '2025-03-01', 'to': '2024-03-01'}, first, TODAY)
    assert (custom.start, custom.end) == (date(2024, 3, 1), date(2025, 3, 1))
    assert resolve_period({'period': 'custom', 'from': 'nope'}, first, TODAY).key == 'all'
    assert resolve_period({'period': 'bogus'}, first, TODAY).key == 'all'
    # Never before the first entry, never after today, never inverted.
    early = resolve_period({'period': '2019'}, first, TODAY)
    assert early.start == early.end == first
    # Year 0 does not exist; it falls back instead of failing.
    assert resolve_period({'period': '0000'}, first, TODAY).key == 'all'


def test_summary_uses_weighted_average_when_given():
    assert summary([]) is None
    assert summary([3, None, 1, 2]) == {'avg': 2, 'min': 1, 'max': 3, 'last': 2}
    assert summary([3, 1], average=1.5)['avg'] == 1.5


def test_reading_timeline_interpolates_and_skips_drops():
    timeline = ReadingTimeline([(date(2025, 1, 1), 1000), (date(2025, 1, 11), 1100),
                                (date(2025, 1, 5), 900), (date(2025, 1, 21), 1300)])
    assert timeline.at(date(2025, 1, 6)) == pytest.approx(1050)
    assert timeline.at(date(2024, 1, 1)) == 1000
    assert timeline.at(date(2026, 1, 1)) == 1300
    assert timeline.distance(date(2025, 1, 12), date(2025, 1, 21)) == pytest.approx(200)


def test_whole_history_matches_vehicle_figures(history, test_user, labels):
    stats = build_statistics(history, test_user, {}, TODAY)
    fuel = stats['fuels'][0]
    expected = history.get_average_consumption('L/100km', 'L')
    assert fuel['rows']['consumption']['avg'] == pytest.approx(expected)
    # Spans: 40/500, 35/500, (20+25)/1000 -> 8, 7, 4.5 L/100km.
    assert [point['value'] for point in fuel['consumption_chart']] == pytest.approx([8, 7, 4.5])
    assert fuel['rows']['consumption']['min'] == pytest.approx(4.5)
    assert fuel['rows']['consumption']['last'] == pytest.approx(4.5)
    assert (fuel['fill_ups'], fuel['full'], fuel['missed']) == (5, 4, 0)
    assert fuel['volume'] == pytest.approx(150)
    assert fuel['rows']['price']['avg'] == pytest.approx(233 / 150)
    assert stats['costs']['total'] == pytest.approx(233 + 210)
    assert stats['distance']['distance'] == pytest.approx(2000)
    assert stats['costs']['per_distance'] == pytest.approx(443 / 2000)
    assert [station['name'] for station in fuel['stations']] == ['Shell', 'BP']


def test_period_limits_every_figure(history, test_user, labels):
    stats = build_statistics(history, test_user, {'period': 'custom', 'from': '2025-02-01',
                                                  'to': '2025-03-31'}, TODAY)
    fuel = stats['fuels'][0]
    assert fuel['fill_ups'] == 2
    assert [point['value'] for point in fuel['consumption_chart']] == pytest.approx([7])
    assert fuel['rows']['days_between']['avg'] == pytest.approx((31 + 28) / 2)
    assert stats['costs']['total'] == pytest.approx(56 + 32 + 200)
    assert stats['costs']['months'] == ['2025-02', '2025-03']
    assert stats['costs']['monthly_totals'] == pytest.approx([256, 32])
    labels = {group['key'] for group in stats['costs']['breakdown']}
    assert labels == {'fuel', 'maintenance'}
    # Readings interpolate across the period edges: 1 Feb is 21 days into a
    # 31-day, 500 km gap; 31 Mar is 21 days into the next 31-day gap.
    assert stats['distance']['distance'] == pytest.approx(500 - 500 * 21 / 31 + 500 + 500 * 21 / 31,
                                                          rel=0.02)


def test_missed_fill_up_drops_only_its_span(history, test_user, labels):
    log = FuelLog.query.filter_by(odometer=10500).one()
    log.is_missed = True
    db.session.commit()
    fuel = build_statistics(history, test_user, {}, TODAY)['fuels'][0]
    assert [point['value'] for point in fuel['consumption_chart']] == pytest.approx([8, 4.5])
    assert fuel['missed'] == 1


def test_mpg_follows_the_account_unit(history, test_user, labels):
    test_user.consumption_unit = 'mpg'
    db.session.commit()
    fuel = build_statistics(history, test_user, {}, TODAY)['fuels'][0]
    assert fuel['consumption_unit'] == 'mpg'
    assert fuel['rows']['consumption']['avg'] == pytest.approx(history.get_average_consumption('mpg', 'L'))


def test_years_cover_every_calendar_year(history, test_user, labels):
    rows = build_statistics(history, test_user, {'period': '2025'}, TODAY)['yearly']
    assert [row['year'] for row in rows] == [2024, 2025]
    assert rows[0]['fuel_cost'] == pytest.approx(45)
    assert rows[1]['other_cost'] == pytest.approx(210)
    assert rows[1]['consumption'] == pytest.approx(history.get_average_consumption('L/100km', 'L'))


def test_adblue_stays_out_of_yearly_volume_and_price(history, test_user, labels):
    history.fuel_type = 'diesel'
    db.session.add(FuelLog(vehicle_id=history.id, user_id=test_user.id, date=date(2025, 3, 20),
                           odometer=11200, volume=10, total_cost=30, price_per_unit=3,
                           fuel_type='adblue', is_full_tank=True))
    db.session.commit()
    stats = build_statistics(history, test_user, {}, TODAY)
    row = stats['yearly'][1]
    # 2025 diesel: 40 + 35 + 20 + 25 litres for 188; AdBlue's 30 is fuel cost only.
    assert row['volume'] == pytest.approx(120)
    assert row['average_price'] == pytest.approx(188 / 120)
    assert row['fuel_cost'] == pytest.approx(218)
    # The overview's "other expenses" leaves every fuel cost out, AdBlue included.
    assert stats['costs']['fuel'] == pytest.approx(263)
    assert stats['costs']['total'] - stats['costs']['fuel'] == pytest.approx(210)


def test_charging_costs_count_for_electric_vehicles(app, test_user, labels):
    vehicle = Vehicle(owner_id=test_user.id, name='EV', vehicle_type='car', fuel_type='electric',
                      odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    for day, odometer, cost in ((date(2025, 1, 1), 100, 10), (date(2025, 2, 1), 600, 12)):
        db.session.add(ChargingSession(vehicle_id=vehicle.id, user_id=test_user.id, date=day,
                                       odometer=odometer, kwh_added=40, total_cost=cost))
    db.session.commit()
    stats = build_statistics(vehicle, test_user, {}, TODAY)
    assert stats['fuels'] == []
    assert [group['key'] for group in stats['costs']['breakdown']] == ['charging']
    assert stats['costs']['charging'] == pytest.approx(22)
    assert stats['distance']['distance'] == pytest.approx(500)


def test_empty_vehicle_has_no_statistics(app, test_user, sample_vehicle, labels):
    assert build_statistics(sample_vehicle, test_user, {}, TODAY) is None


def test_page_renders_for_the_owner(auth_client, history):
    assert auth_client.get(f'/vehicles/{history.id}/statistics?period=0000').status_code == 200
    response = auth_client.get(f'/vehicles/{history.id}/statistics?period=2025')
    assert response.status_code == 200
    assert 'statistics-data' in response.text
    assert 'Year by year' in response.text
    assert auth_client.get(f'/vehicles/{history.id}').text.count(
        f'/vehicles/{history.id}/statistics') == 1


def test_page_renders_without_entries(auth_client, sample_vehicle):
    response = auth_client.get(f'/vehicles/{sample_vehicle.id}/statistics')
    assert response.status_code == 200
    assert 'Nothing has been logged for this vehicle yet.' in response.text


def test_page_refuses_other_users(client, history):
    other = User(username='other', email='other@example.com')
    other.set_password('OtherPass123!')
    db.session.add(other)
    db.session.commit()
    client.post('/auth/login', data={'username': 'other', 'password': 'OtherPass123!'})
    response = client.get(f'/vehicles/{history.id}/statistics')
    assert response.status_code == 302
