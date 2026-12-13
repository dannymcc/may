import io
import re
import pytest
from datetime import date
from app import db
from app.models import Attachment, Expense, EXPENSE_CATEGORIES, Garage, User, Vehicle


def _upload(filename, content=b'fake-image-bytes'):
    """Build a file tuple for a multipart POST."""
    return (io.BytesIO(content), filename)


class TestExpenseIndex:
    def test_index_requires_auth(self, client):
        resp = client.get('/expenses/', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_index_returns_200(self, auth_client):
        resp = auth_client.get('/expenses/')
        assert resp.status_code == 200

    def test_index_shows_expenses(self, auth_client, sample_expense):
        resp = auth_client.get('/expenses/')
        assert resp.status_code == 200


class TestExpenseFilters:
    @pytest.fixture
    def records(self, test_user, sample_vehicle):
        garage = Garage(owner_id=test_user.id, name='Second garage')
        stranger = User(username='expense-outsider', email='outsider@example.com')
        stranger.set_password('TestPass123!')
        db.session.add_all([garage, stranger])
        db.session.flush()
        second = Vehicle(owner_id=test_user.id, name='Second vehicle', vehicle_type='car', garage=garage)
        private = Vehicle(owner_id=stranger.id, name='Private vehicle', vehicle_type='car')
        db.session.add_all([second, private])
        db.session.flush()
        rows = [
            (sample_vehicle, 'maintenance', 'Oil CHANGE 100%_done', 75, 'Workshop'),
            (sample_vehicle, 'insurance', 'Annual cover', 500, 'Insurer'),
            (second, 'maintenance', 'Oil change second car', 100, 'Workshop'),
            (private, 'maintenance', 'Private oil change', 900, 'Private vendor'),
        ]
        for vehicle, category, description, cost, vendor in rows:
            db.session.add(Expense(vehicle_id=vehicle.id, user_id=vehicle.owner_id,
                                   date=date(2026, 12, 1), category=category,
                                   description=description, cost=cost, vendor=vendor))
        db.session.commit()
        return sample_vehicle, second, private

    def test_combined_filters_and_vendor_totals(self, auth_client, records):
        first, second, private = records
        body = auth_client.get('/expenses/', query_string={
            'vehicle': first.id, 'category': 'maintenance', 'description': '  oil change  '
        }).get_data(as_text=True)
        assert 'Oil CHANGE 100%_done' in body
        assert 'Annual cover' not in body
        assert 'Oil change second car' not in body
        assert 'Private oil change' not in body and 'Private vendor' not in body
        assert '75.00' in body and '175.00' not in body
        assert 'Insurer' not in body
        assert f'value="{first.id}" selected' in body
        assert 'value="maintenance" selected' in body
        assert 'value="oil change"' in body

    @pytest.mark.parametrize('filters,expected,excluded', [
        ({'category': 'insurance'}, 'Annual cover', 'Oil CHANGE'),
        ({'description': 'second CAR'}, 'Oil change second car', 'Annual cover'),
        ({'description': '%_'}, 'Oil CHANGE 100%_done', 'Oil change second car'),
    ])
    def test_individual_filters(self, auth_client, records, filters, expected, excluded):
        body = auth_client.get('/expenses/', query_string=filters).get_data(as_text=True)
        assert expected in body and excluded not in body

    @pytest.mark.parametrize('vehicle', ['private', 'invalid', '99999999999999999999999'])
    def test_vehicle_filter_cannot_escape_access_scope(self, auth_client, records, vehicle):
        vehicle_id = records[2].id if vehicle == 'private' else vehicle
        body = auth_client.get('/expenses/', query_string={'vehicle': vehicle_id}).get_data(as_text=True)
        assert 'No matching expenses' in body
        assert 'Private oil change' not in body and 'Private vehicle' not in body
        assert 'Private vendor' not in body

    def test_selected_garage_limits_rows_and_vehicle_options(self, auth_client, records):
        first, second, _ = records
        auth_client.post('/garages/select', data={'garage': second.garage_id})
        body = auth_client.get('/expenses/', query_string={'category': 'maintenance'}).get_data(as_text=True)
        assert 'Oil change second car' in body and 'Oil CHANGE 100%_done' not in body
        options = re.search(r'<select id="expense-vehicle".*?</select>', body, re.S).group()
        assert f'value="{first.id}"' not in options
        body = auth_client.get('/expenses/', query_string={'vehicle': first.id}).get_data(as_text=True)
        assert 'No matching expenses' in body and 'Oil CHANGE 100%_done' not in body

    def test_no_matches_keeps_controls_and_clear_link(self, auth_client, records):
        body = auth_client.get('/expenses/', query_string={'description': '<missing>'}).get_data(as_text=True)
        assert 'No matching expenses' in body and 'Clear filters' in body
        assert 'id="expense-vehicle"' in body
        assert 'value="&lt;missing&gt;"' in body
        assert 'Spend by Vendor' not in body
        cleared = auth_client.get('/expenses/').get_data(as_text=True)
        assert 'Annual cover' in cleared and 'Oil change second car' in cleared
        assert 'Clear filters' not in cleared

    def test_empty_account_retains_onboarding(self, auth_client):
        body = auth_client.get('/expenses/').get_data(as_text=True)
        assert 'Start tracking your vehicle expenses.' in body
        assert 'No matching expenses' not in body


class TestExpenseNew:
    def test_new_requires_auth(self, client):
        resp = client.get('/expenses/new', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_get_new_form_returns_200(self, auth_client, sample_vehicle):
        resp = auth_client.get('/expenses/new')
        assert resp.status_code == 200

    def test_create_expense(self, auth_client, sample_vehicle, test_user):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-02-10',
            'category': 'maintenance',
            'description': 'Tire rotation',
            'cost': '50.00',
        }, follow_redirects=True)
        assert resp.status_code == 200
        expense = Expense.query.filter_by(
            vehicle_id=sample_vehicle.id,
            description='Tire rotation'
        ).first()
        assert expense is not None
        assert expense.cost == 50.0
        assert expense.user_id == test_user.id

    def test_create_expense_with_optional_fields(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-02-15',
            'category': 'insurance',
            'description': 'Annual insurance',
            'cost': '500.00',
            'vendor': 'Insurance Co',
            'notes': 'Full coverage',
        }, follow_redirects=True)
        assert resp.status_code == 200
        expense = Expense.query.filter_by(description='Annual insurance').first()
        assert expense is not None
        assert expense.vendor == 'Insurance Co'


class TestMarkMaintenancePerformed:
    """One expense can stamp several maintenance schedules (#387)."""

    def _schedule(self, vehicle, user, name, maintenance_type='oil_change'):
        from app.models import MaintenanceSchedule
        schedule = MaintenanceSchedule(
            vehicle_id=vehicle.id, user_id=user.id, name=name,
            maintenance_type=maintenance_type, interval_months=12, interval_km=15000,
        )
        db.session.add(schedule)
        db.session.commit()
        return schedule

    def _expense_data(self, vehicle, schedule_ids):
        return {
            'vehicle_id': str(vehicle.id),
            'date': '2026-10-01',
            'category': 'maintenance',
            'description': 'Workshop visit',
            'cost': '180.00',
            'odometer': '20000',
            'maintenance_schedule_id': schedule_ids,
        }

    def test_expense_marks_multiple_schedules(self, auth_client, sample_vehicle, test_user):
        first = self._schedule(sample_vehicle, test_user, 'Oil change')
        second = self._schedule(sample_vehicle, test_user, 'Brake fluid', 'brake_fluid')
        resp = auth_client.post('/expenses/new', data=self._expense_data(
            sample_vehicle, [str(first.id), str(second.id)]), follow_redirects=True)
        assert resp.status_code == 200
        for schedule in (first, second):
            db.session.refresh(schedule)
            assert schedule.last_performed_date == date(2026, 10, 1)
            assert schedule.last_performed_odometer == 20000
            assert schedule.next_due_date == date(2027, 10, 1)
            assert schedule.next_due_odometer == 35000

    def test_single_schedule_still_works(self, auth_client, sample_vehicle, test_user):
        schedule = self._schedule(sample_vehicle, test_user, 'Oil change')
        resp = auth_client.post('/expenses/new', data=self._expense_data(
            sample_vehicle, str(schedule.id)), follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2026, 10, 1)

    def test_other_vehicle_schedule_is_ignored(self, auth_client, sample_vehicle, test_user):
        from app.models import Vehicle
        other_vehicle = Vehicle(owner_id=test_user.id, name='Second car',
                                vehicle_type='car', fuel_type='petrol', odometer_unit='km')
        db.session.add(other_vehicle)
        db.session.commit()
        schedule = self._schedule(other_vehicle, test_user, 'Oil change')
        resp = auth_client.post('/expenses/new', data=self._expense_data(
            sample_vehicle, str(schedule.id)), follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(schedule)
        assert schedule.last_performed_date is None

    def test_form_offers_multiple_selection(self, auth_client, sample_vehicle, test_user):
        self._schedule(sample_vehicle, test_user, 'Oil change')
        body = auth_client.get('/expenses/new').get_data(as_text=True)
        assert re.search(r'<select name="maintenance_schedule_id"[^>]*multiple', body)


class TestExpenseEdit:
    def test_edit_requires_auth(self, client, sample_expense):
        resp = client.get(f'/expenses/{sample_expense.id}/edit', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_get_edit_form_returns_200(self, auth_client, sample_expense):
        resp = auth_client.get(f'/expenses/{sample_expense.id}/edit')
        assert resp.status_code == 200

    def test_edit_expense(self, auth_client, sample_expense):
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit', data={
            'date': '2024-01-20',
            'category': 'maintenance',
            'description': 'Updated oil change',
            'cost': '85.00',
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_expense)
        assert sample_expense.description == 'Updated oil change'
        assert sample_expense.cost == 85.0

    def test_edit_form_no_odometer_omits_literal_none(self, auth_client, sample_expense):
        """Regression for #217: an expense without an odometer must not
        render value="None" into the odometer input, which would be
        submitted back and break the save."""
        assert sample_expense.odometer is None
        resp = auth_client.get(f'/expenses/{sample_expense.id}/edit')
        assert resp.status_code == 200
        assert b'value="None"' not in resp.data

    def test_edit_notes_persist_without_odometer(self, auth_client, sample_expense):
        """Regression for #217: editing notes on an expense that has no
        odometer must persist. The buggy edit form rendered value="None"
        for the odometer field; simulate that round-trip and confirm the
        notes are saved rather than silently discarded."""
        assert sample_expense.odometer is None
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit', data={
            'date': '2024-01-20',
            'category': 'maintenance',
            'description': 'Oil change',
            'cost': '75.00',
            'odometer': 'None',  # what the buggy template submitted
            'notes': 'Remember to check the filter next time',
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(sample_expense)
        assert sample_expense.notes == 'Remember to check the filter next time'
        assert sample_expense.odometer is None

    def test_edit_notes_change_persists(self, auth_client, test_user, sample_vehicle):
        """An expense that already has notes must save an updated notes value."""
        expense = Expense(
            vehicle_id=sample_vehicle.id,
            user_id=test_user.id,
            date=date(2024, 4, 1),
            category='repairs',
            description='Clutch',
            cost=300.0,
            notes='Original notes',
        )
        db.session.add(expense)
        db.session.commit()

        resp = auth_client.post(f'/expenses/{expense.id}/edit', data={
            'date': '2024-04-01',
            'category': 'repairs',
            'description': 'Clutch',
            'cost': '300.00',
            'odometer': 'None',
            'notes': 'Updated notes after inspection',
        }, follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(expense)
        assert expense.notes == 'Updated notes after inspection'


class TestExpenseDelete:
    def test_delete_requires_auth(self, client, sample_expense):
        resp = client.post(f'/expenses/{sample_expense.id}/delete', follow_redirects=False)
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']

    def test_delete_expense(self, auth_client, sample_expense):
        expense_id = sample_expense.id
        resp = auth_client.post(f'/expense_id/delete'.replace('expense_id', str(expense_id)),
                                follow_redirects=True)
        # Use correct URL
        resp = auth_client.post(f'/expenses/{expense_id}/delete', follow_redirects=True)
        assert resp.status_code == 200
        assert db.session.get(Expense, expense_id) is None


class TestExpenseAttachments:
    def test_create_expense_with_two_attachments(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-05-01',
            'category': 'repairs',
            'description': 'Two receipts',
            'cost': '99.00',
            'attachment': [_upload('receipt-one.jpg'), _upload('receipt-two.png')],
        }, content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200

        expense = Expense.query.filter_by(description='Two receipts').first()
        assert expense is not None
        names = sorted(a.original_filename for a in expense.attachments.all())
        assert names == ['receipt-one.jpg', 'receipt-two.png']

    def test_create_expense_with_single_attachment(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-05-02',
            'category': 'repairs',
            'description': 'One receipt',
            'cost': '10.00',
            'attachment': _upload('single.pdf'),
        }, content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200

        expense = Expense.query.filter_by(description='One receipt').first()
        attachments = expense.attachments.all()
        assert len(attachments) == 1
        assert attachments[0].original_filename == 'single.pdf'
        assert attachments[0].file_type == 'pdf'

    def test_disallowed_extension_is_skipped_and_reported(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-05-03',
            'category': 'repairs',
            'description': 'Mixed uploads',
            'cost': '20.00',
            'attachment': [_upload('notes.exe'), _upload('receipt.jpg')],
        }, content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        assert b'notes.exe' in resp.data

        expense = Expense.query.filter_by(description='Mixed uploads').first()
        attachments = expense.attachments.all()
        assert len(attachments) == 1
        assert attachments[0].original_filename == 'receipt.jpg'

    def test_edit_adds_further_attachments(self, auth_client, sample_expense):
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit', data={
            'date': '2024-01-20',
            'category': 'maintenance',
            'description': 'Oil change',
            'cost': '75.00',
            'attachment': [_upload('a.jpg'), _upload('b.jpg')],
        }, content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        assert sample_expense.attachments.count() == 2

    def test_index_links_to_attachments(self, auth_client, sample_expense):
        attachment = Attachment(
            filename='abc123_receipt.jpg',
            original_filename='receipt.jpg',
            file_type='jpg',
            expense_id=sample_expense.id,
        )
        db.session.add(attachment)
        db.session.commit()

        resp = auth_client.get('/expenses/')
        assert resp.status_code == 200
        assert b'/api/uploads/abc123_receipt.jpg' in resp.data
        assert b'receipt.jpg' in resp.data

    def test_delete_attachment_removes_only_that_row(self, auth_client, sample_expense):
        first = Attachment(filename='one.jpg', original_filename='one.jpg',
                           file_type='jpg', expense_id=sample_expense.id)
        second = Attachment(filename='two.jpg', original_filename='two.jpg',
                            file_type='jpg', expense_id=sample_expense.id)
        db.session.add_all([first, second])
        db.session.commit()
        first_id = first.id

        resp = auth_client.post(
            f'/expenses/{sample_expense.id}/attachments/{first_id}/delete',
            follow_redirects=True)
        assert resp.status_code == 200
        assert db.session.get(Attachment, first_id) is None
        assert sample_expense.attachments.count() == 1


class TestExpenseCategories:
    def test_inspection_category_exists(self):
        category_keys = [k for k, _ in EXPENSE_CATEGORIES]
        assert 'inspection' in category_keys

    def test_create_inspection_expense(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-03-01',
            'category': 'inspection',
            'description': 'Annual MOT inspection',
            'cost': '55.00',
        }, follow_redirects=True)
        assert resp.status_code == 200
        expense = Expense.query.filter_by(description='Annual MOT inspection').first()
        assert expense is not None
        assert expense.category == 'inspection'

    def test_expense_list_shows_odometer(self, auth_client, test_user, sample_vehicle):
        expense = Expense(
            vehicle_id=sample_vehicle.id,
            user_id=test_user.id,
            date=date(2024, 3, 1),
            category='maintenance',
            description='Oil change with odometer',
            cost=40.0,
            odometer=12345.0,
        )
        db.session.add(expense)
        db.session.commit()
        resp = auth_client.get('/expenses/')
        assert resp.status_code == 200
        assert b'12345' in resp.data

    def test_maintenance_odometer_updates_last_odometer(self, auth_client, sample_vehicle):
        # #286 — the odometer logged with a maintenance expense should show up
        # as the vehicle's latest reading.
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'date': '2024-03-05',
            'category': 'maintenance',
            'description': 'Oil change',
            'cost': '75.00',
            'odometer': '23450',
        }, follow_redirects=True)
        assert resp.status_code == 200

        resp = auth_client.get(f'/api/vehicles/{sample_vehicle.id}/last-odometer')
        assert resp.status_code == 200
        assert resp.get_json()['odometer'] == 23450

    def test_expense_list_shows_expandable_details(self, auth_client, test_user, sample_vehicle):
        expense = Expense(
            vehicle_id=sample_vehicle.id,
            user_id=test_user.id,
            date=date(2024, 3, 2),
            category='repairs',
            description='Brake pads',
            cost=120.0,
            vendor='AutoShop Ltd',
            notes='Front brakes replaced',
        )
        db.session.add(expense)
        db.session.commit()
        resp = auth_client.get('/expenses/')
        assert resp.status_code == 200
        assert b'AutoShop Ltd' in resp.data
        assert b'Front brakes replaced' in resp.data


class TestExpenseRedirects:
    """Saving an expense returns to the expenses list unless the user came
    from a vehicle page (#283)."""

    def _payload(self, vehicle, **overrides):
        data = {
            'vehicle_id': str(vehicle.id),
            'date': '2024-04-01',
            'category': 'maintenance',
            'description': 'Redirect test',
            'cost': '25.00',
        }
        data.update(overrides)
        return data

    def test_create_redirects_to_expenses(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data=self._payload(sample_vehicle),
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/expenses/')

    def test_create_returns_to_vehicle_when_requested(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new',
                                data=self._payload(sample_vehicle, return_to='vehicle'),
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith(f'/vehicles/{sample_vehicle.id}')

    def test_edit_redirects_to_expenses(self, auth_client, sample_expense):
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit',
                                data=self._payload(sample_expense.vehicle),
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/expenses/')

    def test_edit_returns_to_vehicle_when_requested(self, auth_client, sample_expense):
        vehicle_id = sample_expense.vehicle_id
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit',
                                data=self._payload(sample_expense.vehicle, return_to='vehicle'),
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith(f'/vehicles/{vehicle_id}')

    def test_delete_redirects_to_expenses(self, auth_client, sample_expense):
        resp = auth_client.post(f'/expenses/{sample_expense.id}/delete',
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/expenses/')

    def test_delete_returns_to_vehicle_when_requested(self, auth_client, sample_expense):
        vehicle_id = sample_expense.vehicle_id
        resp = auth_client.post(f'/expenses/{sample_expense.id}/delete?return_to=vehicle',
                                follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith(f'/vehicles/{vehicle_id}')

    def test_vehicle_page_expense_links_carry_return_to(self, auth_client, sample_expense):
        resp = auth_client.get(f'/vehicles/{sample_expense.vehicle_id}')
        assert resp.status_code == 200
        assert b'return_to=vehicle' in resp.data

    def test_form_from_vehicle_page_includes_hidden_field(self, auth_client, sample_vehicle):
        resp = auth_client.get(f'/expenses/new?vehicle_id={sample_vehicle.id}&return_to=vehicle')
        assert resp.status_code == 200
        assert b'name="return_to" value="vehicle"' in resp.data

    def test_form_from_expenses_page_omits_hidden_field(self, auth_client, sample_vehicle):
        resp = auth_client.get('/expenses/new')
        assert resp.status_code == 200
        assert b'name="return_to"' not in resp.data
