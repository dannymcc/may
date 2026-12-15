"""Set or reset recurring maintenance while logging an expense (#478)."""
import re
from datetime import date

import pytest

from app import db
from app.models import (
    Expense, MaintenanceEvent, MaintenanceSchedule, Reminder, User, Vehicle,
)


def _form(vehicle, **extra):
    data = {
        'vehicle_id': str(vehicle.id),
        'date': '2026-10-01',
        'category': 'maintenance',
        'description': 'Transmission oil change',
        'cost': '240.00',
        'odometer': '96000',
    }
    data.update(extra)
    return data


def _schedule(vehicle, user, **kwargs):
    values = dict(vehicle_id=vehicle.id, user_id=user.id, name='Transmission oil',
                  maintenance_type='transmission', interval_months=96, interval_km=80000,
                  last_performed_date=date(2018, 9, 1), last_performed_odometer=15000)
    values.update(kwargs)
    schedule = MaintenanceSchedule(**values)
    schedule.calculate_next_due()
    db.session.add(schedule)
    db.session.commit()
    return schedule


class TestFormSection:
    def test_section_is_collapsed_by_default(self, auth_client, sample_vehicle, test_user):
        _schedule(sample_vehicle, test_user)
        body = auth_client.get('/expenses/new').get_data(as_text=True)
        section = re.search(r'<details id="maintenance-section"[^>]*>', body).group()
        assert ' open' not in section
        assert 'name="create_schedule"' in body
        assert 'name="schedule_interval_distance"' in body
        assert 'name="schedule_interval_months"' in body

    def test_edit_form_offers_the_section(self, auth_client, sample_vehicle, test_user, sample_expense):
        _schedule(sample_vehicle, test_user)
        body = auth_client.get(f'/expenses/{sample_expense.id}/edit').get_data(as_text=True)
        assert 'id="maintenance-section"' in body
        assert re.search(r'<select name="maintenance_schedule_id"[^>]*multiple', body)

    def test_distance_label_uses_vehicle_unit(self, auth_client, test_user):
        vehicle = Vehicle(owner_id=test_user.id, name='Imperial', vehicle_type='car',
                          fuel_type='petrol', odometer_unit='mi')
        db.session.add(vehicle)
        db.session.commit()
        body = auth_client.get(f'/expenses/new?vehicle_id={vehicle.id}').get_data(as_text=True)
        assert re.search(r'id="schedule-interval-distance-label"[^>]*>Every \(miles\)</label>', body, re.S)

    def test_hidden_and_ignored_without_maintenance_access(self, auth_client, sample_vehicle,
                                                           test_user, monkeypatch):
        # No shipped role may write expenses but not maintenance; guard the
        # combination anyway rather than let the expense form bypass it.
        original = User.can_write
        monkeypatch.setattr(User, 'can_write',
                            lambda self, scope: scope != 'maintenance' and original(self, scope))
        schedule = _schedule(sample_vehicle, test_user)
        body = auth_client.get('/expenses/new').get_data(as_text=True)
        assert 'maintenance-section' not in body
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id),
            create_schedule='on', schedule_interval_months='12'))
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2018, 9, 1)
        assert MaintenanceSchedule.query.count() == 1


class TestLinkExistingSchedule:
    def test_marks_schedule_performed_and_records_history(self, auth_client, sample_vehicle, test_user):
        schedule = _schedule(sample_vehicle, test_user)
        resp = auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)), follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2026, 10, 1)
        assert schedule.last_performed_odometer == 96000
        assert schedule.next_due_date == date(2034, 10, 1)
        assert schedule.next_due_odometer == 176000
        # Like "mark as done", both the old and new completions are kept.
        performed = {e.performed_date for e in MaintenanceEvent.query.filter_by(schedule_id=schedule.id)}
        assert performed == {date(2018, 9, 1), date(2026, 10, 1)}

    def test_closes_open_auto_reminder(self, auth_client, sample_vehicle, test_user):
        schedule = _schedule(sample_vehicle, test_user)
        reminder = Reminder(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                            title='Transmission oil', reminder_type='service',
                            due_date=date(2026, 9, 1), maintenance_schedule_id=schedule.id)
        db.session.add(reminder)
        db.session.commit()
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(reminder)
        assert reminder.is_completed

    def test_older_expense_does_not_wind_schedule_back(self, auth_client, sample_vehicle, test_user):
        schedule = _schedule(sample_vehicle, test_user, last_performed_date=date(2026, 11, 1),
                             last_performed_odometer=97000)
        resp = auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)), follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2026, 11, 1)
        assert schedule.last_performed_odometer == 97000
        assert 'was not changed' in resp.get_data(as_text=True)
        assert Expense.query.filter_by(description='Transmission oil change').count() == 1

    def test_same_day_expense_still_resets(self, auth_client, sample_vehicle, test_user):
        schedule = _schedule(sample_vehicle, test_user, last_performed_date=date(2026, 10, 1),
                             last_performed_odometer=95000)
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(schedule)
        assert schedule.last_performed_odometer == 96000

    def test_edit_can_link_a_schedule(self, auth_client, sample_vehicle, test_user, sample_expense):
        schedule = _schedule(sample_vehicle, test_user)
        resp = auth_client.post(f'/expenses/{sample_expense.id}/edit', data=_form(
            sample_vehicle, date='2026-11-02', odometer='97000',
            maintenance_schedule_id=str(schedule.id)), follow_redirects=True)
        assert resp.status_code == 200
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2026, 11, 2)
        assert schedule.last_performed_odometer == 97000

    def test_other_vehicle_schedule_is_ignored_on_edit(self, auth_client, sample_vehicle,
                                                       test_user, sample_expense):
        other = Vehicle(owner_id=test_user.id, name='Other', vehicle_type='car',
                        fuel_type='petrol', odometer_unit='km')
        db.session.add(other)
        db.session.commit()
        schedule = _schedule(other, test_user)
        auth_client.post(f'/expenses/{sample_expense.id}/edit', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2018, 9, 1)

    def test_unshared_vehicle_schedule_is_ignored(self, auth_client, sample_vehicle, admin_user):
        stranger = Vehicle(owner_id=admin_user.id, name='Not mine', vehicle_type='car',
                           fuel_type='petrol', odometer_unit='km')
        db.session.add(stranger)
        db.session.commit()
        schedule = _schedule(stranger, admin_user)
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2018, 9, 1)

    def test_inactive_schedule_is_ignored(self, auth_client, sample_vehicle, test_user):
        schedule = _schedule(sample_vehicle, test_user, is_active=False)
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(schedule)
        assert schedule.last_performed_date == date(2018, 9, 1)

    def test_without_reading_uses_latest_vehicle_reading(self, auth_client, sample_vehicle,
                                                         test_user, sample_fuel_log):
        schedule = _schedule(sample_vehicle, test_user)
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, odometer='', maintenance_schedule_id=str(schedule.id)))
        db.session.refresh(schedule)
        assert schedule.last_performed_odometer == sample_fuel_log.odometer


class TestCreateSchedule:
    def test_creates_schedule_from_expense(self, auth_client, sample_vehicle, test_user):
        resp = auth_client.post('/expenses/new', data=_form(
            sample_vehicle, create_schedule='on', schedule_name='',
            schedule_interval_distance='80000', schedule_interval_months='96'),
            follow_redirects=True)
        assert resp.status_code == 200
        schedule = MaintenanceSchedule.query.one()
        assert schedule.vehicle_id == sample_vehicle.id
        assert schedule.user_id == test_user.id
        assert schedule.name == 'Transmission oil change'
        assert schedule.maintenance_type == 'custom'
        assert schedule.interval_km == 80000
        assert schedule.interval_miles is None
        assert schedule.interval_months == 96
        assert schedule.last_performed_date == date(2026, 10, 1)
        assert schedule.last_performed_odometer == 96000
        assert schedule.next_due_date == date(2034, 10, 1)
        assert schedule.next_due_odometer == 176000
        assert schedule.is_active and schedule.auto_remind
        assert MaintenanceEvent.query.filter_by(schedule_id=schedule.id).count() == 1
        assert Expense.query.filter_by(description='Transmission oil change').count() == 1
        assert 'Maintenance schedule &#34;Transmission oil change&#34; created' in resp.get_data(as_text=True)

    def test_custom_name(self, auth_client, sample_vehicle):
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, create_schedule='on', schedule_name='Gearbox oil',
            schedule_interval_months='96'))
        schedule = MaintenanceSchedule.query.one()
        assert schedule.name == 'Gearbox oil'
        assert schedule.interval_km is None

    def test_miles_vehicle_stores_miles(self, auth_client, test_user):
        vehicle = Vehicle(owner_id=test_user.id, name='Imperial', vehicle_type='car',
                          fuel_type='petrol', odometer_unit='mi')
        db.session.add(vehicle)
        db.session.commit()
        auth_client.post('/expenses/new', data=_form(
            vehicle, create_schedule='on', schedule_interval_distance='50000'))
        schedule = MaintenanceSchedule.query.one()
        assert schedule.interval_miles == 50000
        assert schedule.interval_km is None
        assert schedule.next_due_odometer == 146000

    def test_hours_vehicle_stores_hours(self, auth_client, test_user):
        vehicle = Vehicle(owner_id=test_user.id, name='Tractor', vehicle_type='other',
                          fuel_type='diesel', tracking_unit='hours')
        db.session.add(vehicle)
        db.session.commit()
        auth_client.post('/expenses/new', data=_form(
            vehicle, odometer='1200', create_schedule='on', schedule_interval_distance='250'))
        schedule = MaintenanceSchedule.query.one()
        assert schedule.interval_hours == 250
        assert schedule.interval_km is None and schedule.interval_miles is None
        assert schedule.next_due_odometer == 1450

    def test_service_category_creates_full_service(self, auth_client, sample_vehicle):
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, category='service', create_schedule='on',
            schedule_interval_months='12'))
        assert MaintenanceSchedule.query.one().maintenance_type == 'full_service'

    @pytest.mark.parametrize('distance,months', [('', ''), ('0', '-3'), ('abc', ''),
                                                 ('1e400', ''), ('', '99999'), ('', 'inf')])
    def test_needs_an_interval(self, auth_client, sample_vehicle, distance, months):
        resp = auth_client.post('/expenses/new', data=_form(
            sample_vehicle, create_schedule='on', schedule_interval_distance=distance,
            schedule_interval_months=months), follow_redirects=True)
        assert resp.status_code == 200
        assert MaintenanceSchedule.query.count() == 0
        # The expense itself is still saved.
        assert Expense.query.filter_by(description='Transmission oil change').count() == 1
        assert 'No maintenance schedule was created' in resp.get_data(as_text=True)

    def test_unticked_box_creates_nothing(self, auth_client, sample_vehicle):
        auth_client.post('/expenses/new', data=_form(
            sample_vehicle, schedule_interval_months='12'))
        assert MaintenanceSchedule.query.count() == 0

    def test_create_from_edit(self, auth_client, sample_vehicle, sample_expense):
        auth_client.post(f'/expenses/{sample_expense.id}/edit', data=_form(
            sample_vehicle, create_schedule='on', schedule_interval_months='12'))
        schedule = MaintenanceSchedule.query.one()
        assert schedule.last_performed_date == date(2026, 10, 1)
        assert schedule.next_due_date == date(2027, 10, 1)
