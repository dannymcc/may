"""MOT and Service expense categories (#385)."""
import io
import json
from datetime import date

from app import db
from app.models import (
    Expense, MaintenanceSchedule, Reminder, EXPENSE_CATEGORIES, REMINDER_EXPENSE_CATEGORIES,
)


def _keys():
    return [key for key, _label in EXPENSE_CATEGORIES]


class TestCategoryList:
    def test_mot_and_service_are_categories(self):
        assert 'mot' in _keys()
        assert 'service' in _keys()

    def test_existing_categories_are_kept(self):
        # Existing expenses keep their category: nothing is renamed or removed.
        for key in ('maintenance', 'inspection', 'repairs', 'other'):
            assert key in _keys()

    def test_labels(self):
        labels = dict(EXPENSE_CATEGORIES)
        assert str(labels['mot']) == 'MOT'
        assert str(labels['service']) == 'Service'

    def test_category_label_filter(self, app):
        render = app.jinja_env.filters['category_label']
        with app.test_request_context():
            assert str(render('mot')) == 'MOT'
            assert str(render('service')) == 'Service'


class TestReminderMapping:
    def test_mot_reminder_maps_to_mot(self):
        assert REMINDER_EXPENSE_CATEGORIES['mot'] == 'mot'
        assert Reminder(reminder_type='mot').expense_category() == 'mot'

    def test_service_reminder_maps_to_service(self):
        assert REMINDER_EXPENSE_CATEGORIES['service'] == 'service'
        assert Reminder(reminder_type='service').expense_category() == 'service'

    def test_expense_form_preselects_mot(self, auth_client, sample_vehicle, test_user):
        reminder = Reminder(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                            title='Service due', reminder_type='service',
                            due_date=date(2026, 6, 1), recurrence='none')
        db.session.add(reminder)
        db.session.commit()
        body = auth_client.get(f'/expenses/new?reminder_id={reminder.id}').get_data(as_text=True)
        assert '<option value="service" selected>' in body


class TestFormsAndViews:
    def test_create_mot_expense(self, auth_client, sample_vehicle):
        resp = auth_client.post('/expenses/new', data={
            'vehicle_id': str(sample_vehicle.id), 'date': '2026-03-01',
            'category': 'mot', 'description': 'MOT test', 'cost': '54.85',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert Expense.query.filter_by(description='MOT test').one().category == 'mot'

    def test_index_shows_labels(self, auth_client, sample_vehicle, test_user):
        for category, description in (('mot', 'Annual test'), ('service', 'Annual service')):
            db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                                   date=date(2026, 3, 1), category=category,
                                   description=description, cost=50))
        db.session.commit()
        body = auth_client.get('/expenses/').get_data(as_text=True)
        assert '<option value="mot"' in body
        assert '<option value="service"' in body
        assert '>MOT</td>' in body
        assert '>Service</td>' in body

    def test_filter_by_service(self, auth_client, sample_vehicle, test_user):
        db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                               date=date(2026, 3, 1), category='service',
                               description='Annual service', cost=200))
        db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                               date=date(2026, 3, 2), category='parking',
                               description='Car park', cost=5))
        db.session.commit()
        body = auth_client.get('/expenses/?category=service').get_data(as_text=True)
        assert 'Annual service' in body
        assert 'Car park' not in body

    def test_service_expense_counts_as_maintenance_history(self, auth_client, sample_vehicle, test_user):
        db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                               date=date(2026, 3, 1), category='service',
                               description='Main dealer service', cost=200))
        db.session.commit()
        body = auth_client.get('/maintenance/history').get_data(as_text=True)
        assert 'Main dealer service' in body

    def test_full_service_schedule_completion_files_a_service_expense(
            self, auth_client, sample_vehicle, test_user):
        schedule = MaintenanceSchedule(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                                       name='Full service', maintenance_type='full_service',
                                       interval_months=12)
        oil = MaintenanceSchedule(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                                  name='Oil change', maintenance_type='oil_change',
                                  interval_months=12)
        db.session.add_all([schedule, oil])
        db.session.commit()
        for item in (schedule, oil):
            auth_client.post(f'/maintenance/{item.id}/complete', data={
                'performed_date': '2026-03-01', 'odometer': '20000',
                'create_expense': 'on', 'actual_cost': '100',
            })
        assert Expense.query.filter_by(description='Full service').one().category == 'service'
        assert Expense.query.filter_by(description='Oil change').one().category == 'maintenance'

    def test_api_docs_list_new_categories(self, auth_client):
        body = auth_client.get('/api/docs').get_data(as_text=True)
        assert '>mot</code>' in body
        assert '>service</code>' in body


class TestApiAndImport:
    def test_api_lists_new_categories(self, client, api_headers):
        data = client.get('/api/v1/categories', headers=api_headers).get_json()
        ids = [c['id'] for c in data['categories']]
        assert 'mot' in ids and 'service' in ids

    def test_api_accepts_mot_category(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/expenses', headers=api_headers, json={
            'date': '2026-03-01',
            'category': 'mot', 'description': 'MOT', 'cost': 54.85,
        })
        assert resp.status_code in (200, 201), resp.get_data(as_text=True)
        assert Expense.query.filter_by(description='MOT').one().category == 'mot'

    def test_csv_import_keeps_service_category(self, app, test_user, sample_vehicle):
        from app.routes.api import create_record
        record = create_record(
            'expenses',
            {'date': '2026-03-01', 'category': 'Service', 'description': 'Service', 'cost': '150'},
            sample_vehicle.id, test_user.id, 'auto')
        assert record.category == 'service'
