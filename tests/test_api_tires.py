"""Tests for managing tire sets over the REST API v1 (#458)."""
from datetime import date

import pytest

from app import db
from app.models import (
    User, Vehicle, TireSet, TireFitment, Tire, TireMeasurement,
    ROLE_CONTRIBUTOR, ROLE_VIEWER,
)
from app.permissions import scope_for_endpoint


def _make_set(vehicle, user, name='Summer', **fields):
    tire_set = TireSet(vehicle_id=vehicle.id, user_id=user.id, name=name, **fields)
    db.session.add(tire_set)
    db.session.commit()
    return tire_set


def _fit(tire_set, axle='all', fitted=date(2024, 4, 1), odometer=10000,
         removed=None, removed_odometer=None):
    fitment = TireFitment(tire_set_id=tire_set.id, axle=axle, fitted_date=fitted,
                          fitted_odometer=odometer, removed_date=removed,
                          removed_odometer=removed_odometer)
    db.session.add(fitment)
    db.session.commit()
    return fitment


def _measure(tire_set, label='Front left', depth=7.0, measured=date(2024, 5, 1),
             position='front_left', odometer=None):
    tire = Tire(tire_set=tire_set, label=label)
    measurement = TireMeasurement(tire=tire, measured_date=measured, depth_mm=depth,
                                  position=position, odometer=odometer)
    db.session.add_all([tire, measurement])
    db.session.commit()
    return measurement


@pytest.fixture
def tire_set(app, test_user, sample_vehicle):
    return _make_set(sample_vehicle, test_user)


@pytest.fixture
def other_vehicle(app, admin_user):
    vehicle = Vehicle(owner_id=admin_user.id, name='Admin Car', vehicle_type='car')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


@pytest.fixture
def other_set(other_vehicle, admin_user):
    return _make_set(other_vehicle, admin_user, name='Not yours')


def _user_key(username, role, vehicle):
    user = User(username=username, email=f'{username}@example.com', role=role)
    user.set_password('TestPass123!')
    db.session.add(user)
    db.session.commit()
    vehicle.shared_users.append(user)
    key = user.generate_api_key()
    db.session.commit()
    return {'X-API-Key': key}


# ---------------------------------------------------------------------------
# Tire sets
# ---------------------------------------------------------------------------

class TestTireSets:
    def test_requires_api_key(self, client, sample_vehicle):
        resp = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets')
        assert resp.status_code == 401

    def test_list_empty(self, client, api_headers, sample_vehicle):
        resp = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json() == {'tire_sets': [], 'count': 0}

    def test_list_includes_fitting_and_tread(self, client, api_headers, sample_vehicle, tire_set):
        _fit(tire_set, axle='front')
        _measure(tire_set)
        resp = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers)
        data = resp.get_json()
        assert data['count'] == 1
        item = data['tire_sets'][0]
        assert item['name'] == 'Summer'
        assert item['is_fitted'] is True
        assert item['current_axle'] == 'front'
        assert item['fitments'][0]['fitted_odometer'] == 10000
        assert item['tread_tracking'] is True
        assert item['tires'][0]['label'] == 'Front left'
        assert item['tires'][0]['latest_measurement']['depth_mm'] == 7.0

    def test_list_filters_retired(self, client, api_headers, sample_vehicle, test_user, tire_set):
        _make_set(sample_vehicle, test_user, name='Old', is_retired=True)
        url = f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets'
        names = lambda q: [s['name'] for s in client.get(url + q, headers=api_headers)
                           .get_json()['tire_sets']]
        assert names('') == ['Summer', 'Old']
        assert names('?retired=true') == ['Old']
        assert names('?retired=false') == ['Summer']

    def test_list_other_users_vehicle_is_404(self, client, api_headers, other_vehicle, other_set):
        resp = client.get(f'/api/v1/vehicles/{other_vehicle.id}/tire-sets', headers=api_headers)
        assert resp.status_code == 404
        assert resp.get_json()['code'] == 'not_found'

    def test_create(self, client, api_headers, sample_vehicle, test_user):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers, json={
            'name': 'Michelin Alpin 6', 'tire_type': 'winter', 'size': '205/55 R16',
            'purchase_date': '2024-10-01', 'purchase_odometer': 12000, 'cost': '450,50',
            'notes': 'Stored at the garage', 'tread_warning_mm': 4, 'tread_replace_mm': 3,
        })
        assert resp.status_code == 201
        data = resp.get_json()
        assert data['name'] == 'Michelin Alpin 6'
        assert data['tire_type'] == 'winter'
        assert data['cost'] == 450.5
        assert data['is_fitted'] is False
        assert data['is_retired'] is False
        tire_set = db.session.get(TireSet, data['id'])
        assert tire_set.vehicle_id == sample_vehicle.id
        assert tire_set.user_id == test_user.id
        assert tire_set.purchase_date == date(2024, 10, 1)

    def test_create_defaults_tire_type(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers,
                           json={'name': 'Spare set'})
        assert resp.status_code == 201
        assert resp.get_json()['tire_type'] == 'all_season'

    @pytest.mark.parametrize('body, message', [
        ({'tire_type': 'winter'}, 'name is required'),
        ({'name': '   '}, 'name'),
        ({'name': 'x' * 101}, 'name'),
        ({'name': 'A', 'tire_type': 'racing'}, 'tire_type must be one of'),
        ({'name': 'A', 'purchase_date': '01/10/2024'}, 'purchase_date'),
        ({'name': 'A', 'cost': 'cheap'}, 'cost'),
        ({'name': 'A', 'purchase_odometer': -5}, 'purchase_odometer'),
        ({'name': 'A', 'tread_warning_mm': 101}, 'tread_warning_mm'),
        ({'name': 'A', 'tread_warning_mm': 2, 'tread_replace_mm': 3}, 'tread_warning_mm cannot'),
        ({'name': 'A', 'is_retired': 'yes'}, 'is_retired'),
        ({'name': 'A', 'size': 12}, 'size'),
    ])
    def test_create_validation(self, client, api_headers, sample_vehicle, body, message):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers, json=body)
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'validation_error'
        assert message in resp.get_json()['error']
        assert TireSet.query.count() == 0

    def test_create_requires_json(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=api_headers,
                           data='name=x')
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'invalid_request'

    def test_create_on_other_users_vehicle_is_404(self, client, api_headers, other_vehicle):
        resp = client.post(f'/api/v1/vehicles/{other_vehicle.id}/tire-sets', headers=api_headers,
                           json={'name': 'Sneaky'})
        assert resp.status_code == 404
        assert TireSet.query.count() == 0

    def test_get(self, client, api_headers, tire_set):
        resp = client.get(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['id'] == tire_set.id

    def test_get_missing_is_404(self, client, api_headers):
        assert client.get('/api/v1/tire-sets/9999', headers=api_headers).status_code == 404

    def test_get_other_users_set_is_404(self, client, api_headers, other_set):
        resp = client.get(f'/api/v1/tire-sets/{other_set.id}', headers=api_headers)
        assert resp.status_code == 404
        assert resp.get_json()['code'] == 'not_found'

    def test_shared_vehicle_is_visible(self, client, sample_vehicle, tire_set):
        headers = _user_key('partner', 'editor', sample_vehicle)
        assert client.get(f'/api/v1/tire-sets/{tire_set.id}', headers=headers).status_code == 200

    def test_patch_changes_only_sent_fields(self, client, api_headers, tire_set):
        tire_set.size = '205/55 R16'
        db.session.commit()
        resp = client.patch(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers,
                            json={'name': 'Summer (old)', 'is_retired': True})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['name'] == 'Summer (old)'
        assert data['is_retired'] is True
        assert data['size'] == '205/55 R16'

    def test_put_clears_nullable_fields(self, client, api_headers, tire_set):
        tire_set.cost = 300
        db.session.commit()
        resp = client.put(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers,
                          json={'cost': None, 'purchase_date': None})
        assert resp.status_code == 200
        assert db.session.get(TireSet, tire_set.id).cost is None

    def test_patch_validation_leaves_set_unchanged(self, client, api_headers, tire_set):
        resp = client.patch(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers,
                            json={'name': 'Renamed', 'tire_type': 'racing'})
        assert resp.status_code == 400
        assert db.session.get(TireSet, tire_set.id).name == 'Summer'

    def test_patch_threshold_checked_against_stored_value(self, client, api_headers, tire_set):
        tire_set.tread_replace_mm = 3
        db.session.commit()
        resp = client.patch(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers,
                            json={'tread_warning_mm': 2})
        assert resp.status_code == 400

    def test_patch_other_users_set_is_404(self, client, api_headers, other_set):
        resp = client.patch(f'/api/v1/tire-sets/{other_set.id}', headers=api_headers,
                            json={'name': 'Mine now'})
        assert resp.status_code == 404
        assert db.session.get(TireSet, other_set.id).name == 'Not yours'

    def test_delete(self, client, api_headers, tire_set):
        _fit(tire_set)
        _measure(tire_set)
        resp = client.delete(f'/api/v1/tire-sets/{tire_set.id}', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['success'] is True
        assert TireSet.query.count() == 0
        assert TireFitment.query.count() == 0
        assert TireMeasurement.query.count() == 0

    def test_delete_other_users_set_is_404(self, client, api_headers, other_set):
        resp = client.delete(f'/api/v1/tire-sets/{other_set.id}', headers=api_headers)
        assert resp.status_code == 404
        assert db.session.get(TireSet, other_set.id) is not None

    def test_tire_types(self, client, api_headers):
        data = client.get('/api/v1/tire-types', headers=api_headers).get_json()
        assert {t['id'] for t in data['tire_types']} == {'summer', 'winter', 'all_season', 'other'}
        assert data['axles'] == ['all', 'front', 'rear']
        assert 'front_left' in {p['id'] for p in data['positions']}


# ---------------------------------------------------------------------------
# Fitting and removing
# ---------------------------------------------------------------------------

class TestFitAndRemove:
    def test_fit(self, client, api_headers, tire_set):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/fit', headers=api_headers,
                           json={'axle': 'all', 'date': '2024-04-01', 'odometer': 10000})
        assert resp.status_code == 201
        data = resp.get_json()
        assert data['tire_set_id'] == tire_set.id
        assert data['fitted_date'] == '2024-04-01'
        assert data['fitted_odometer'] == 10000
        assert data['removed_odometer'] is None
        assert data['displaced_tire_set_ids'] == []
        assert db.session.get(TireSet, tire_set.id).is_fitted

    def test_fit_defaults_to_today_and_latest_reading(self, client, api_headers, sample_fuel_log, tire_set):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/fit', headers=api_headers)
        assert resp.status_code == 201
        data = resp.get_json()
        assert data['axle'] == 'all'
        assert data['fitted_date'] == date.today().isoformat()
        assert data['fitted_odometer'] == sample_fuel_log.odometer

    def test_fit_takes_the_previous_set_off(self, client, api_headers, sample_vehicle, test_user, tire_set):
        _fit(tire_set)
        winter = _make_set(sample_vehicle, test_user, name='Winter')
        resp = client.post(f'/api/v1/tire-sets/{winter.id}/fit', headers=api_headers,
                           json={'date': '2024-11-01', 'odometer': 15000})
        assert resp.status_code == 201
        assert resp.get_json()['displaced_tire_set_ids'] == [tire_set.id]
        summer = db.session.get(TireSet, tire_set.id)
        assert not summer.is_fitted
        assert summer.get_distance() == 5000

    def test_fit_one_axle_keeps_the_other_pair(self, client, api_headers, sample_vehicle, test_user, tire_set):
        _fit(tire_set)
        fronts = _make_set(sample_vehicle, test_user, name='New fronts')
        resp = client.post(f'/api/v1/tire-sets/{fronts.id}/fit', headers=api_headers,
                           json={'axle': 'front', 'date': '2024-06-01', 'odometer': 12000})
        assert resp.status_code == 201
        assert resp.get_json()['displaced_tire_set_ids'] == []
        assert db.session.get(TireSet, tire_set.id).current_fitment.axle == 'rear'

    def test_fit_already_fitted_is_409(self, client, api_headers, tire_set):
        _fit(tire_set)
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/fit', headers=api_headers,
                           json={'odometer': 20000})
        assert resp.status_code == 409
        assert resp.get_json()['code'] == 'conflict'

    def test_fit_retired_is_409(self, client, api_headers, tire_set):
        tire_set.is_retired = True
        db.session.commit()
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/fit', headers=api_headers,
                           json={'odometer': 20000})
        assert resp.status_code == 409
        assert TireFitment.query.count() == 0

    @pytest.mark.parametrize('body', [
        {'axle': 'middle'},
        {'date': 'yesterday'},
        {'odometer': -1},
        {'odometer': 'lots'},
    ])
    def test_fit_validation(self, client, api_headers, tire_set, body):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/fit', headers=api_headers, json=body)
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'validation_error'
        assert TireFitment.query.count() == 0

    def test_fit_cannot_precede_current_fitting(self, client, api_headers, sample_vehicle, test_user, tire_set):
        _fit(tire_set, odometer=10000)
        winter = _make_set(sample_vehicle, test_user, name='Winter')
        resp = client.post(f'/api/v1/tire-sets/{winter.id}/fit', headers=api_headers,
                           json={'date': '2024-11-01', 'odometer': 9000})
        assert resp.status_code == 400
        assert db.session.get(TireSet, tire_set.id).is_fitted
        assert not db.session.get(TireSet, winter.id).is_fitted

    def test_fit_other_users_set_is_404(self, client, api_headers, other_set):
        resp = client.post(f'/api/v1/tire-sets/{other_set.id}/fit', headers=api_headers,
                           json={'odometer': 100})
        assert resp.status_code == 404
        assert TireFitment.query.count() == 0

    def test_remove(self, client, api_headers, tire_set):
        fitment = _fit(tire_set)
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/remove', headers=api_headers,
                           json={'date': '2024-10-30', 'odometer': 14500})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['id'] == fitment.id
        assert data['removed_date'] == '2024-10-30'
        assert data['distance'] == 4500
        assert not db.session.get(TireSet, tire_set.id).is_fitted

    def test_remove_not_fitted_is_409(self, client, api_headers, tire_set):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/remove', headers=api_headers,
                           json={'odometer': 100})
        assert resp.status_code == 409

    @pytest.mark.parametrize('body', [
        {'date': '2024-10-30', 'odometer': 9000},
        {'date': '2024-03-01', 'odometer': 14000},
        {'date': '30-10-2024', 'odometer': 14000},
    ])
    def test_remove_validation(self, client, api_headers, tire_set, body):
        _fit(tire_set)
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/remove', headers=api_headers, json=body)
        assert resp.status_code == 400
        assert db.session.get(TireSet, tire_set.id).is_fitted

    def test_remove_other_users_set_is_404(self, client, api_headers, other_set):
        _fit(other_set)
        resp = client.post(f'/api/v1/tire-sets/{other_set.id}/remove', headers=api_headers,
                           json={'odometer': 20000})
        assert resp.status_code == 404
        assert db.session.get(TireSet, other_set.id).is_fitted


class TestFitments:
    def test_correct_a_closed_fitting(self, client, api_headers, tire_set):
        fitment = _fit(tire_set, removed=date(2024, 10, 1), removed_odometer=14000)
        resp = client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers,
                            json={'fitted_odometer': 10500, 'removed_odometer': 14200, 'axle': 'front'})
        assert resp.status_code == 200
        data = resp.get_json()
        assert (data['fitted_odometer'], data['removed_odometer'], data['axle']) == (10500, 14200, 'front')
        assert data['fitted_date'] == '2024-04-01'

    def test_closed_fitting_cannot_end_before_it_starts(self, client, api_headers, tire_set):
        fitment = _fit(tire_set, removed=date(2024, 10, 1), removed_odometer=14000)
        resp = client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers,
                            json={'removed_odometer': 9000})
        assert resp.status_code == 400
        assert db.session.get(TireFitment, fitment.id).removed_odometer == 14000

    def test_open_fitting_cannot_be_ended_here(self, client, api_headers, tire_set):
        fitment = _fit(tire_set)
        resp = client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers,
                            json={'removed_odometer': 15000})
        assert resp.status_code == 400
        assert db.session.get(TireFitment, fitment.id).removed_odometer is None

    def test_open_fitting_cannot_share_an_axle(self, client, api_headers, sample_vehicle, test_user, tire_set):
        _fit(tire_set, axle='front')
        rears = _make_set(sample_vehicle, test_user, name='Rears')
        fitment = _fit(rears, axle='rear')
        resp = client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers,
                            json={'axle': 'all'})
        assert resp.status_code == 409
        assert db.session.get(TireFitment, fitment.id).axle == 'rear'

    @pytest.mark.parametrize('body', [
        {'axle': 'middle'}, {'fitted_odometer': None}, {'fitted_date': 'soon'},
    ])
    def test_validation(self, client, api_headers, tire_set, body):
        fitment = _fit(tire_set)
        resp = client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers, json=body)
        assert resp.status_code == 400

    def test_delete(self, client, api_headers, tire_set):
        fitment = _fit(tire_set)
        resp = client.delete(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers)
        assert resp.status_code == 200
        assert TireFitment.query.count() == 0

    def test_other_users_fitment_is_404(self, client, api_headers, other_set):
        fitment = _fit(other_set)
        assert client.patch(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers,
                            json={'axle': 'front'}).status_code == 404
        assert client.delete(f'/api/v1/tire-fitments/{fitment.id}', headers=api_headers).status_code == 404
        assert db.session.get(TireFitment, fitment.id).axle == 'all'


# ---------------------------------------------------------------------------
# Tread measurements
# ---------------------------------------------------------------------------

class TestMeasurements:
    def test_record_for_a_new_tire(self, client, api_headers, tire_set):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers, json={
            'date': '2024-05-01', 'depth_mm': 7.5, 'position': 'front_left',
            'label': 'Tire A', 'odometer': 11000,
        })
        assert resp.status_code == 201
        data = resp.get_json()
        assert data['tire_label'] == 'Tire A'
        assert data['depth_mm'] == 7.5
        assert data['position'] == 'front_left'
        assert data['odometer'] == 11000
        assert db.session.get(TireSet, tire_set.id).tread_tracking is True

    def test_record_for_an_existing_tire_after_rotation(self, client, api_headers, tire_set):
        first = _measure(tire_set)
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers, json={
            'date': '2024-08-01', 'depth_mm': 6, 'position': 'rear_right', 'tire_id': first.tire_id,
        })
        assert resp.status_code == 201
        assert resp.get_json()['tire_id'] == first.tire_id
        assert Tire.query.count() == 1

    def test_list_newest_first(self, client, api_headers, tire_set):
        old = _measure(tire_set, label='A', measured=date(2024, 1, 1))
        new = _measure(tire_set, label='B', measured=date(2024, 6, 1))
        data = client.get(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers).get_json()
        assert data['count'] == 2
        assert [m['id'] for m in data['measurements']] == [new.id, old.id]

    @pytest.mark.parametrize('body, message', [
        ({'depth_mm': 7, 'label': 'A'}, 'date is required'),
        ({'date': '2024-05-01', 'label': 'A'}, 'depth_mm is required'),
        ({'date': '2024-05-01', 'depth_mm': 7}, 'tire_id or label'),
        ({'date': '2024-05-01', 'depth_mm': 101, 'label': 'A'}, 'depth_mm'),
        ({'date': '2024-05-01', 'depth_mm': -1, 'label': 'A'}, 'depth_mm'),
        ({'date': '2024-05-01', 'depth_mm': 7, 'label': 'A', 'position': 'roof'}, 'position'),
        ({'date': '2024-05-01', 'depth_mm': 7, 'label': 'A', 'odometer': -3}, 'odometer'),
        ({'date': '2024-05-01', 'depth_mm': 7, 'tire_id': 9999}, 'tire_id'),
        ({'date': '2024-05-01', 'depth_mm': 7, 'label': 'x' * 101}, 'label'),
    ])
    def test_validation(self, client, api_headers, tire_set, body, message):
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers, json=body)
        assert resp.status_code == 400
        assert message in resp.get_json()['error']
        assert TireMeasurement.query.count() == 0
        assert Tire.query.count() == 0

    def test_duplicate_label_refused(self, client, api_headers, tire_set):
        _measure(tire_set, label='Tire A')
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers,
                           json={'date': '2024-05-01', 'depth_mm': 7, 'label': 'Tire A'})
        assert resp.status_code == 400

    def test_tire_from_another_set_refused(self, client, api_headers, sample_vehicle, test_user, tire_set):
        other = _measure(_make_set(sample_vehicle, test_user, name='Winter'))
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers,
                           json={'date': '2024-05-01', 'depth_mm': 7, 'tire_id': other.tire_id})
        assert resp.status_code == 400

    def test_tracking_turned_off_is_409(self, client, api_headers, tire_set):
        tire_set.tread_tracking = False
        db.session.commit()
        resp = client.post(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=api_headers,
                           json={'date': '2024-05-01', 'depth_mm': 7, 'label': 'A'})
        assert resp.status_code == 409

    def test_get_and_patch(self, client, api_headers, tire_set):
        measurement = _measure(tire_set)
        resp = client.get(f'/api/v1/tire-measurements/{measurement.id}', headers=api_headers)
        assert resp.get_json()['depth_mm'] == 7.0
        resp = client.patch(f'/api/v1/tire-measurements/{measurement.id}', headers=api_headers,
                            json={'depth_mm': 6.5, 'position': 'rear_left'})
        assert resp.status_code == 200
        updated = db.session.get(TireMeasurement, measurement.id)
        assert (updated.depth_mm, updated.position, updated.measured_date) == (6.5, 'rear_left', date(2024, 5, 1))

    def test_patch_validation(self, client, api_headers, tire_set):
        measurement = _measure(tire_set)
        resp = client.patch(f'/api/v1/tire-measurements/{measurement.id}', headers=api_headers,
                            json={'depth_mm': 'deep'})
        assert resp.status_code == 400
        assert db.session.get(TireMeasurement, measurement.id).depth_mm == 7.0

    def test_delete(self, client, api_headers, tire_set):
        measurement = _measure(tire_set)
        resp = client.delete(f'/api/v1/tire-measurements/{measurement.id}', headers=api_headers)
        assert resp.status_code == 200
        assert TireMeasurement.query.count() == 0

    def test_other_users_measurements_are_404(self, client, api_headers, other_set):
        measurement = _measure(other_set)
        assert client.get(f'/api/v1/tire-sets/{other_set.id}/measurements',
                          headers=api_headers).status_code == 404
        assert client.post(f'/api/v1/tire-sets/{other_set.id}/measurements', headers=api_headers,
                           json={'date': '2024-05-01', 'depth_mm': 7, 'label': 'X'}).status_code == 404
        assert client.get(f'/api/v1/tire-measurements/{measurement.id}',
                          headers=api_headers).status_code == 404
        assert client.patch(f'/api/v1/tire-measurements/{measurement.id}', headers=api_headers,
                            json={'depth_mm': 1}).status_code == 404
        assert client.delete(f'/api/v1/tire-measurements/{measurement.id}',
                             headers=api_headers).status_code == 404
        assert TireMeasurement.query.count() == 1


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

WRITE_ENDPOINTS = [
    'api.api_create_tire_set', 'api.api_update_tire_set', 'api.api_delete_tire_set',
    'api.api_fit_tire_set', 'api.api_remove_tire_set',
    'api.api_update_tire_fitment', 'api.api_delete_tire_fitment',
    'api.api_create_tire_measurement', 'api.api_update_tire_measurement',
    'api.api_delete_tire_measurement',
]


class TestRoles:
    @pytest.mark.parametrize('endpoint', WRITE_ENDPOINTS)
    def test_writes_are_in_the_tires_scope(self, endpoint):
        assert scope_for_endpoint(endpoint) == 'tires'

    @pytest.mark.parametrize('role', [ROLE_VIEWER, ROLE_CONTRIBUTOR])
    def test_restricted_roles_can_read(self, client, sample_vehicle, tire_set, role):
        headers = _user_key('restricted', role, sample_vehicle)
        measurement = _measure(tire_set)
        assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', headers=headers).status_code == 200
        assert client.get(f'/api/v1/tire-sets/{tire_set.id}', headers=headers).status_code == 200
        assert client.get(f'/api/v1/tire-sets/{tire_set.id}/measurements', headers=headers).status_code == 200
        assert client.get(f'/api/v1/tire-measurements/{measurement.id}', headers=headers).status_code == 200

    @pytest.mark.parametrize('role', [ROLE_VIEWER, ROLE_CONTRIBUTOR])
    def test_restricted_roles_cannot_write(self, client, sample_vehicle, tire_set, role):
        headers = _user_key('restricted', role, sample_vehicle)
        measurement = _measure(tire_set)
        fitment = _fit(tire_set)
        requests = [
            ('post', f'/api/v1/vehicles/{sample_vehicle.id}/tire-sets', {'name': 'X'}),
            ('patch', f'/api/v1/tire-sets/{tire_set.id}', {'name': 'X'}),
            ('post', f'/api/v1/tire-sets/{tire_set.id}/remove', {'odometer': 20000}),
            ('post', f'/api/v1/tire-sets/{tire_set.id}/fit', {'odometer': 20000}),
            ('patch', f'/api/v1/tire-fitments/{fitment.id}', {'axle': 'front'}),
            ('delete', f'/api/v1/tire-fitments/{fitment.id}', None),
            ('post', f'/api/v1/tire-sets/{tire_set.id}/measurements',
             {'date': '2024-05-01', 'depth_mm': 7, 'label': 'X'}),
            ('patch', f'/api/v1/tire-measurements/{measurement.id}', {'depth_mm': 1}),
            ('delete', f'/api/v1/tire-measurements/{measurement.id}', None),
            ('delete', f'/api/v1/tire-sets/{tire_set.id}', None),
        ]
        for method, url, body in requests:
            resp = getattr(client, method)(url, headers=headers, json=body)
            assert resp.status_code == 403, (method, url)
            assert resp.get_json()['code'] == 'permission_denied'

        assert TireSet.query.count() == 1
        assert db.session.get(TireSet, tire_set.id).name == 'Summer'
        assert db.session.get(TireFitment, fitment.id).removed_odometer is None
        assert db.session.get(TireMeasurement, measurement.id).depth_mm == 7.0
