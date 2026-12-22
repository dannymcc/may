"""Admins retain instance-wide visibility when vehicle sharing changes (#360)."""
import pytest

from app import db
from app.models import Garage, User, Vehicle


def test_admin_keeps_access_after_being_unshared(admin_client, admin_user, sample_vehicle):
    sample_vehicle.shared_users.append(admin_user)
    admin_user.generate_api_key()
    db.session.commit()
    assert sample_vehicle in admin_user.get_all_vehicles()

    sample_vehicle.shared_users.remove(admin_user)
    db.session.commit()
    assert sample_vehicle in admin_user.get_all_vehicles()
    assert sample_vehicle in admin_user.get_writable_vehicles()
    assert admin_client.get(f'/vehicles/{sample_vehicle.id}').status_code == 200
    headers = {'X-API-Key': admin_user.api_key}
    response = admin_client.get('/api/v1/vehicles', headers=headers)
    assert sample_vehicle.id in {v['id'] for v in response.json['vehicles']}
    assert admin_client.get(f'/api/v1/vehicles/{sample_vehicle.id}', headers=headers).status_code == 200
    exported = admin_client.get('/api/export/json').json
    assert sample_vehicle.id in {v['id'] for v in exported['vehicles']}


@pytest.mark.parametrize('path', ['/vehicles/', '/dashboard', '/fuel/new', '/expenses/new'])
def test_admin_pages_include_private_standalone_vehicle(admin_client, sample_vehicle, path):
    response = admin_client.get(path)
    assert response.status_code == 200
    assert sample_vehicle.name in response.get_data(as_text=True)


@pytest.mark.parametrize('role', ['editor', 'contributor', 'viewer'])
def test_unsharing_still_revokes_non_admin_access(client, sample_vehicle, role):
    user = User(username=f'other-{role}', email=f'{role}@example.com', role=role)
    user.set_password('TestPass123!')
    user.generate_api_key()
    db.session.add(user)
    sample_vehicle.shared_users.append(user)
    db.session.commit()
    headers = {'X-API-Key': user.api_key}
    assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}', headers=headers).status_code == 200

    sample_vehicle.shared_users.remove(user)
    db.session.commit()
    assert sample_vehicle not in user.get_all_vehicles()
    assert client.get('/api/v1/vehicles', headers=headers).json['vehicles'] == []
    assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}', headers=headers).status_code == 404


def test_admin_garage_filter_still_separates_ungrouped_vehicles(admin_client, test_user, sample_vehicle):
    garage = Garage(owner_id=test_user.id, name='Private household')
    grouped = Vehicle(owner_id=test_user.id, name='Grouped vehicle', vehicle_type='car', garage=garage)
    db.session.add_all([garage, grouped])
    db.session.commit()
    assert admin_client.post('/garages/select', data={'garage': 'ungrouped'}).status_code == 302
    body = admin_client.get('/vehicles/').get_data(as_text=True)
    assert sample_vehicle.name in body
    assert grouped.name not in body
    assert admin_client.post('/garages/select', data={'garage': garage.id}).status_code == 302
    body = admin_client.get('/vehicles/').get_data(as_text=True)
    assert grouped.name in body
    assert sample_vehicle.name not in body
