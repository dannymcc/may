"""Automatic MOT reminder from the DVLA MOT expiry date (#386)."""
from datetime import date

import pytest

from app import db
from app.models import Reminder, User, Vehicle
from app.services.dvla import DVLAService
from app.services.mot_reminder import sync_mot_reminder


def _mot(vehicle, user, due, completed=False, title='MOT'):
    reminder = Reminder(vehicle_id=vehicle.id, user_id=user.id, title=title,
                        reminder_type='mot', due_date=due, recurrence='none',
                        is_completed=completed)
    db.session.add(reminder)
    db.session.commit()
    return reminder


def _sync(vehicle, previous, expiry, user):
    vehicle.mot_expiry = expiry
    result = sync_mot_reminder(vehicle, previous, user.id)
    db.session.commit()
    return result


def _mots(vehicle):
    return Reminder.query.filter_by(vehicle_id=vehicle.id, reminder_type='mot').order_by(Reminder.id).all()


class TestSyncMotReminder:
    def test_creates_reminder_on_expiry(self, app, sample_vehicle, test_user):
        with app.test_request_context():
            reminder = _sync(sample_vehicle, None, date(2027, 4, 30), test_user)
        assert reminder is not None
        assert reminder.reminder_type == 'mot'
        assert reminder.due_date == date(2027, 4, 30)
        assert reminder.title == 'MOT due'
        assert reminder.recurrence == 'none'
        assert reminder.notify_days_before == 30
        assert reminder.user_id == sample_vehicle.owner_id
        assert not reminder.is_completed

    def test_no_expiry_does_nothing(self, app, sample_vehicle, test_user):
        with app.test_request_context():
            assert _sync(sample_vehicle, None, None, test_user) is None
        assert _mots(sample_vehicle) == []

    def test_same_date_is_idempotent(self, app, sample_vehicle, test_user):
        with app.test_request_context():
            _sync(sample_vehicle, None, date(2027, 4, 30), test_user)
            assert _sync(sample_vehicle, date(2027, 4, 30), date(2027, 4, 30), test_user) is None
        assert len(_mots(sample_vehicle)) == 1

    def test_moves_reminder_tracking_previous_expiry(self, app, sample_vehicle, test_user):
        with app.test_request_context():
            first = _sync(sample_vehicle, None, date(2026, 4, 30), test_user)
            first.notification_sent = True
            db.session.commit()
            moved = _sync(sample_vehicle, date(2026, 4, 30), date(2027, 4, 28), test_user)
        assert moved.id == first.id
        assert moved.due_date == date(2027, 4, 28)
        assert moved.notification_sent is False
        assert len(_mots(sample_vehicle)) == 1

    def test_users_own_reminder_on_the_expiry_is_reused(self, app, sample_vehicle, test_user):
        own = _mot(sample_vehicle, test_user, date(2027, 4, 30), title='Book MOT')
        with app.test_request_context():
            assert _sync(sample_vehicle, None, date(2027, 4, 30), test_user) is None
        assert [r.id for r in _mots(sample_vehicle)] == [own.id]

    def test_users_own_reminder_elsewhere_is_left_alone(self, app, sample_vehicle, test_user):
        own = _mot(sample_vehicle, test_user, date(2027, 4, 1), title='Book MOT')
        with app.test_request_context():
            assert _sync(sample_vehicle, date(2026, 4, 30), date(2027, 4, 30), test_user) is None
        db.session.refresh(own)
        assert own.due_date == date(2027, 4, 1)
        assert len(_mots(sample_vehicle)) == 1

    def test_completed_reminder_is_never_reopened_or_moved(self, app, sample_vehicle, test_user):
        done = _mot(sample_vehicle, test_user, date(2026, 4, 30), completed=True)
        with app.test_request_context():
            # The DVLA still reports the date the user has already dealt with.
            assert _sync(sample_vehicle, None, date(2026, 4, 30), test_user) is None
            # A new expiry after the test gets a fresh reminder instead.
            new = _sync(sample_vehicle, date(2026, 4, 30), date(2027, 4, 30), test_user)
        db.session.refresh(done)
        assert done.is_completed and done.due_date == date(2026, 4, 30)
        assert new.id != done.id and new.due_date == date(2027, 4, 30)

    def test_archived_vehicle_gets_nothing(self, app, sample_vehicle, test_user):
        sample_vehicle.is_active = False
        with app.test_request_context():
            assert _sync(sample_vehicle, None, date(2027, 4, 30), test_user) is None
        assert _mots(sample_vehicle) == []

    def test_other_reminder_types_are_ignored(self, app, sample_vehicle, test_user):
        db.session.add(Reminder(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                                title='Tax', reminder_type='tax', due_date=date(2027, 4, 30)))
        db.session.commit()
        with app.test_request_context():
            assert _sync(sample_vehicle, None, date(2027, 4, 30), test_user) is not None


@pytest.fixture
def dvla(monkeypatch):
    """Stub the DVLA service; set ``expiry`` on the returned dict to change it."""
    state = {'expiry': date(2027, 4, 30)}
    monkeypatch.setattr(DVLAService, 'is_configured', staticmethod(lambda: True))
    monkeypatch.setattr(DVLAService, 'lookup_vehicle', staticmethod(lambda reg: (True, {
        'mot_status': 'Valid', 'mot_expiry_date': state['expiry'],
        'tax_status': 'Taxed', 'tax_due_date': None, 'colour': 'BLUE',
    })))
    return state


class TestDvlaRefresh:
    def _refresh(self, client, vehicle):
        return client.post(f'/api/vehicles/{vehicle.id}/dvla-refresh')

    def test_refresh_creates_reminder(self, auth_client, sample_vehicle, dvla):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        resp = self._refresh(auth_client, sample_vehicle)
        assert resp.status_code == 200
        data = resp.get_json()
        reminders = _mots(sample_vehicle)
        assert len(reminders) == 1
        assert data['mot_reminder_id'] == reminders[0].id
        assert reminders[0].due_date == date(2027, 4, 30)

    def test_repeat_refresh_does_not_duplicate(self, auth_client, sample_vehicle, dvla):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        self._refresh(auth_client, sample_vehicle)
        resp = self._refresh(auth_client, sample_vehicle)
        assert resp.get_json()['mot_reminder_id'] is None
        assert len(_mots(sample_vehicle)) == 1

    def test_new_expiry_moves_the_reminder(self, auth_client, sample_vehicle, dvla):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        self._refresh(auth_client, sample_vehicle)
        dvla['expiry'] = date(2028, 4, 27)
        self._refresh(auth_client, sample_vehicle)
        reminders = _mots(sample_vehicle)
        assert len(reminders) == 1
        assert reminders[0].due_date == date(2028, 4, 27)

    def test_completed_then_new_expiry_creates_next(self, auth_client, sample_vehicle, dvla):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        self._refresh(auth_client, sample_vehicle)
        first = _mots(sample_vehicle)[0]
        first.is_completed = True
        db.session.commit()
        dvla['expiry'] = date(2028, 4, 27)
        self._refresh(auth_client, sample_vehicle)
        reminders = _mots(sample_vehicle)
        assert [(r.due_date, r.is_completed) for r in reminders] == [
            (date(2027, 4, 30), True), (date(2028, 4, 27), False)]

    def test_no_expiry_from_dvla(self, auth_client, sample_vehicle, dvla):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        dvla['expiry'] = None
        assert self._refresh(auth_client, sample_vehicle).status_code == 200
        assert _mots(sample_vehicle) == []

    def test_account_without_reminder_access_gets_none(self, auth_client, sample_vehicle,
                                                       dvla, monkeypatch):
        sample_vehicle.registration = 'AB12CDE'
        db.session.commit()
        original = User.can_write
        monkeypatch.setattr(User, 'can_write',
                            lambda self, scope: scope != 'reminders' and original(self, scope))
        assert self._refresh(auth_client, sample_vehicle).status_code == 200
        assert _mots(sample_vehicle) == []
        db.session.refresh(sample_vehicle)
        assert sample_vehicle.mot_expiry == date(2027, 4, 30)
