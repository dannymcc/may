"""Price per kWh derived from the total cost of a charge (#420)."""
from datetime import date

import pytest

from app import db
from app.models import Vehicle, ChargingSession


@pytest.fixture
def ev(app, test_user):
    vehicle = Vehicle(owner_id=test_user.id, name='Leaf', vehicle_type='car',
                      fuel_type='electric', odometer_unit='km')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


def _session(test_user, ev, **kwargs):
    return ChargingSession(vehicle_id=ev.id, user_id=test_user.id, date=date(2026, 5, 1), **kwargs)


class TestFillDerivedCosts:
    def test_price_derived_from_total(self, app, test_user, ev):
        charge = _session(test_user, ev, kwh_added=40.0, total_cost=10.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh == 0.25
        assert charge.total_cost == 10.0

    def test_price_rounded_to_three_places(self, app, test_user, ev):
        charge = _session(test_user, ev, kwh_added=3.0, total_cost=1.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh == 0.333

    def test_total_still_derived_from_price(self, app, test_user, ev):
        charge = _session(test_user, ev, kwh_added=30.0, cost_per_kwh=0.25)
        charge.fill_derived_costs()
        assert charge.total_cost == 7.5

    def test_entered_values_never_overwritten(self, app, test_user, ev):
        charge = _session(test_user, ev, kwh_added=30.0, cost_per_kwh=0.25, total_cost=9.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh == 0.25
        assert charge.total_cost == 9.0

    def test_free_charge_gives_zero_price(self, app, test_user, ev):
        charge = _session(test_user, ev, kwh_added=20.0, total_cost=0.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh == 0.0

    @pytest.mark.parametrize('kwh', [None, 0.0])
    def test_no_price_without_energy(self, app, test_user, ev, kwh):
        charge = _session(test_user, ev, kwh_added=kwh, total_cost=10.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh is None


class TestFormDerivesPrice:
    def test_new_session_derives_price(self, auth_client, ev):
        resp = auth_client.post('/charging/new', data={
            'vehicle_id': ev.id, 'date': '2026-05-01',
            'kwh_added': '40', 'total_cost': '12',
        }, follow_redirects=True)
        assert resp.status_code == 200
        charge = ChargingSession.query.one()
        assert charge.cost_per_kwh == 0.3
        assert charge.total_cost == 12.0

    def test_edit_derives_price_when_cleared(self, auth_client, test_user, ev):
        charge = _session(test_user, ev, kwh_added=40.0, cost_per_kwh=0.2, total_cost=8.0)
        db.session.add(charge)
        db.session.commit()
        auth_client.post(f'/charging/{charge.id}/edit', data={
            'vehicle_id': ev.id, 'date': '2026-05-01',
            'kwh_added': '40', 'cost_per_kwh': '', 'total_cost': '10',
        })
        db.session.refresh(charge)
        assert charge.cost_per_kwh == 0.25
        assert charge.total_cost == 10.0

    def test_form_derives_price_client_side(self, auth_client, ev):
        html = auth_client.get('/charging/new').get_data(as_text=True)
        assert 'costPerKwhWasDerived' in html
        assert 'function calculateChargeCosts()' in html

    def test_history_shows_price_per_kwh(self, auth_client, test_user, ev):
        db.session.add(_session(test_user, ev, kwh_added=40.0, cost_per_kwh=0.275, total_cost=11.0))
        db.session.commit()
        html = auth_client.get('/charging/').get_data(as_text=True)
        assert '0.275 GBP/kWh' in html


class TestApiDerivesPrice:
    def test_create_derives_price(self, client, api_headers, ev):
        resp = client.post(f'/api/v1/vehicles/{ev.id}/charging',
                           json={'date': '2026-05-01', 'kwh_added': 50, 'total_cost': 15},
                           headers=api_headers)
        assert resp.status_code == 201
        assert resp.get_json()['cost_per_kwh'] == 0.3

    def test_update_fills_blank_price(self, client, api_headers, test_user, ev):
        charge = _session(test_user, ev, kwh_added=50.0)
        db.session.add(charge)
        db.session.commit()
        resp = client.patch(f'/api/v1/charging/{charge.id}', json={'total_cost': 20},
                            headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['cost_per_kwh'] == 0.4

    def test_update_keeps_entered_price(self, client, api_headers, test_user, ev):
        charge = _session(test_user, ev, kwh_added=50.0, cost_per_kwh=0.3, total_cost=15.0)
        db.session.add(charge)
        db.session.commit()
        resp = client.patch(f'/api/v1/charging/{charge.id}', json={'total_cost': 20},
                            headers=api_headers)
        assert resp.get_json()['cost_per_kwh'] == 0.3
        assert resp.get_json()['total_cost'] == 20.0


class TestDerivationRejectsNonsense:
    """Nothing is derived from non-finite or negative figures (review of #420)."""

    @pytest.mark.parametrize('total', [float('inf'), float('nan'), -5.0])
    def test_no_price_from_unusable_total(self, app, test_user, ev, total):
        charge = _session(test_user, ev, kwh_added=20.0, total_cost=total)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh is None

    @pytest.mark.parametrize('kwh', [float('inf'), float('nan'), -20.0])
    def test_no_price_from_unusable_energy(self, app, test_user, ev, kwh):
        charge = _session(test_user, ev, kwh_added=kwh, total_cost=10.0)
        charge.fill_derived_costs()
        assert charge.cost_per_kwh is None

    @pytest.mark.parametrize('price', [float('inf'), float('nan'), -0.3])
    def test_no_total_from_unusable_price(self, app, test_user, ev, price):
        charge = _session(test_user, ev, kwh_added=20.0, cost_per_kwh=price)
        charge.fill_derived_costs()
        assert charge.total_cost is None

    def test_api_does_not_store_infinite_price(self, client, api_headers, ev):
        resp = client.post(f'/api/v1/vehicles/{ev.id}/charging',
                           json={'date': '2026-05-01', 'kwh_added': 20, 'total_cost': 'inf'},
                           headers=api_headers)
        assert resp.status_code == 201
        assert resp.get_json()['cost_per_kwh'] is None
