"""Quick readings reuse mileage history without leaving the vehicle context."""
from datetime import date

import pytest
from app import db
from app.models import OdometerReading, ROLE_VIEWER


@pytest.mark.parametrize('origin,path', [('list', '/vehicles/'), ('archived', '/vehicles/?archived=true'), ('vehicle', '/vehicles/1')])
def test_quick_reading_saves_today_and_returns(auth_client, test_user, sample_vehicle, origin, path):
    if origin == 'vehicle':
        path = f'/vehicles/{sample_vehicle.id}'
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',
                                data={'quick': origin, 'reading': '12345.6'})
    assert response.status_code == 302 and response.location.endswith(path)
    reading = OdometerReading.query.one()
    assert (reading.date, reading.reading, reading.user_id) == (date.today(), 12345.6, test_user.id)
    assert sample_vehicle.get_last_odometer() == 12345.6
    assert b'Meter reading saved.' in auth_client.get(response.location).data


@pytest.mark.parametrize('value', ['', '-1', 'NaN', 'inf', '100000000', 'abc'])
def test_invalid_quick_reading_does_not_save(auth_client, sample_vehicle, value):
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',
                                data={'quick': 'list', 'reading': value})
    assert response.location.endswith('/vehicles/')
    assert OdometerReading.query.count() == 0


def test_quick_reading_does_not_allow_arbitrary_redirect(auth_client, sample_vehicle):
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',
                                data={'quick': 'https://example.com', 'reading': '0'})
    assert response.location.endswith(f'/vehicles/{sample_vehicle.id}/mileage')


def test_quick_reading_respects_viewer_permissions(auth_client, test_user, sample_vehicle):
    test_user.role = ROLE_VIEWER
    db.session.commit()
    for path in ['/vehicles/', f'/vehicles/{sample_vehicle.id}']:
        assert b'data-testid="quick-reading"' not in auth_client.get(path).data
    auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage', data={'quick': 'list', 'reading': '500'})
    assert OdometerReading.query.count() == 0


def test_quick_reading_respects_tessie(auth_client, sample_vehicle, monkeypatch):
    monkeypatch.setattr("app.services.tessie.TessieService.is_configured", lambda: True)
    sample_vehicle.tessie_enabled = True
    sample_vehicle.tessie_vin = 'TEST'
    db.session.commit()
    assert b'data-testid="quick-reading"' not in auth_client.get('/vehicles/').data
    assert auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',
                            data={'quick': 'list', 'reading': '500'}).status_code == 400
    assert OdometerReading.query.count() == 0


def test_quick_reading_uses_hours_label(auth_client, sample_vehicle):
    sample_vehicle.tracking_unit = 'hours'
    db.session.commit()
    html = auth_client.get('/vehicles/').get_data(as_text=True)
    form = html.split('data-testid="quick-reading"')[1]
    assert 'Engine hours (h)' in form
