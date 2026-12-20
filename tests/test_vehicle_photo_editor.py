"""Vehicle crops preserve originals and obey the same access controls as edits."""
from io import BytesIO

import pytest
from PIL import Image
from flask_babel import force_locale

from app import db
from app.models import Attachment, EXPENSE_CATEGORIES, ROLE_VIEWER, Vehicle


def photo(size=(120, 120), mode='RGB'):
    data = BytesIO()
    Image.new(mode, size, (0, 100, 200, 80) if mode == 'RGBA' else 'red').save(data, 'PNG')
    data.seek(0)
    return data, 'crop.png'


def test_cropped_photo_is_normalized_and_original_preserved(auth_client, app, sample_vehicle, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    old = tmp_path / 'original.png'
    old.write_bytes(photo()[0].getvalue())
    sample_vehicle.image_filename = old.name
    db.session.commit()
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': photo((1600, 1600), 'RGBA')})
    assert response.status_code == 200
    assert old.exists()
    assert Attachment.query.filter_by(vehicle_id=sample_vehicle.id).one().filename == old.name
    assert response.json['image_url'].endswith(sample_vehicle.image_filename)
    with Image.open(tmp_path / sample_vehicle.image_filename) as cropped:
        assert cropped.format == 'JPEG' and cropped.mode == 'RGB' and cropped.size == (1024, 1024)


def test_gallery_source_is_not_overwritten_or_duplicated(auth_client, app, sample_vehicle, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    old = tmp_path / 'gallery.png'
    original = photo()[0].getvalue()
    old.write_bytes(original)
    sample_vehicle.image_filename = old.name
    db.session.add(Attachment(vehicle_id=sample_vehicle.id, filename=old.name, original_filename=old.name, file_type='png'))
    db.session.commit()
    assert auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': photo()}).status_code == 200
    assert old.read_bytes() == original
    assert Attachment.query.filter_by(filename=old.name).count() == 1


@pytest.mark.parametrize('content,name', [(b'not an image', 'fake.png'), (b'<svg/>', 'fake.svg'), (b'', 'empty.jpg'), (b'x' * (10 * 1024 * 1024 + 1), 'large.png')])
def test_invalid_crops_leave_photo_unchanged(auth_client, app, sample_vehicle, tmp_path, content, name):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    sample_vehicle.image_filename = 'kept.png'
    db.session.commit()
    assert auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': (BytesIO(content), name)}).status_code == 400
    assert sample_vehicle.image_filename == 'kept.png'
    assert not list(tmp_path.iterdir())
    assert Attachment.query.count() == 0


def test_unreasonable_image_dimensions_are_rejected(auth_client, app, sample_vehicle, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    # A compressed, solid-colour image is small on the wire but expensive to decode.
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': photo((5100, 5000))})
    assert response.status_code == 400 and sample_vehicle.image_filename is None


def test_non_owner_and_viewer_cannot_save(auth_client, app, test_user, sample_vehicle):
    other = Vehicle(owner_id=1, name='Other car', vehicle_type='car')
    db.session.add(other)
    db.session.commit()
    assert auth_client.post(f'/vehicles/{other.id}/image', data={'image': photo()}).status_code == 403
    test_user.role = ROLE_VIEWER
    db.session.commit()
    auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': photo()})
    assert sample_vehicle.image_filename is None
    assert b'id="vehicle-photo-editor"' not in auth_client.get(f'/vehicles/{sample_vehicle.id}').data


def test_photo_save_requires_csrf(auth_client, app, sample_vehicle):
    app.config['WTF_CSRF_ENABLED'] = True
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/image', data={'image': photo()})
    assert response.status_code == 400 and sample_vehicle.image_filename is None


def test_german_inspection_category_is_discoverable(app, auth_client, sample_vehicle):
    with force_locale('de'):
        label = str(dict(EXPENSE_CATEGORIES)['mot'])
        assert 'Hauptuntersuchung' in label and 'TÜV-Gebühren' in label
        assert app.jinja_env.filters['category_label']('mot') == label
    # The existing category ID continues to accept records without any migration.
    from app.models import Expense
    auth_client.post('/expenses/new', data={'vehicle_id': sample_vehicle.id, 'date': '2026-12-20', 'category': 'mot', 'description': 'TÜV', 'cost': '150'})
    assert Expense.query.filter_by(description='TÜV').one().category == 'mot'


def test_form_crop_preserves_previous_main_photo(auth_client, app, sample_vehicle, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    old = tmp_path / 'form-original.png'
    old.write_bytes(photo()[0].getvalue())
    sample_vehicle.image_filename = old.name
    db.session.commit()
    response = auth_client.post(f'/vehicles/{sample_vehicle.id}/edit', data={
        'name': sample_vehicle.name, 'vehicle_type': 'car', 'fuel_type': 'petrol',
        'image': photo(), 'is_active': 'on',
    })
    assert response.status_code == 302 and old.exists()
    assert sample_vehicle.image_filename != old.name
    assert Attachment.query.filter_by(filename=old.name).count() == 1
