"""Moving a reminder on the web edit page must allow a fresh notification."""
from datetime import date, timedelta

import pytest

from app import db
from app.models import Reminder
from app.services.notifications import NotificationService
from app.services.reminder_processor import process_due_reminders


@pytest.fixture
def notified_reminder(test_user, sample_vehicle):
    reminder = Reminder(
        vehicle_id=sample_vehicle.id,
        user_id=test_user.id,
        title='Annual service',
        reminder_type='service',
        due_date=date.today() + timedelta(days=2),
        recurrence='none',
        notify_days_before=7,
        notification_sent=True,
    )
    db.session.add(reminder)
    db.session.commit()
    return reminder


def _edit(client, reminder, **overrides):
    data = {
        'title': reminder.title,
        'reminder_type': reminder.reminder_type,
        'due_date': reminder.due_date.isoformat(),
        'recurrence': 'none',
        'recurrence_interval': '1',
        'notify_days_before': '7',
    }
    data.update(overrides)
    resp = client.post(f'/reminders/{reminder.id}/edit', data=data, follow_redirects=True)
    assert resp.status_code == 200
    db.session.refresh(reminder)
    return resp


def test_new_due_date_clears_the_sent_flag(auth_client, notified_reminder):
    new_date = notified_reminder.due_date + timedelta(days=30)

    _edit(auth_client, notified_reminder, due_date=new_date.isoformat())

    assert notified_reminder.due_date == new_date
    assert notified_reminder.notification_sent is False


def test_same_due_date_keeps_the_sent_flag(auth_client, notified_reminder):
    _edit(auth_client, notified_reminder, title='Full service')

    assert notified_reminder.title == 'Full service'
    assert notified_reminder.notification_sent is True


def test_invalid_due_date_changes_nothing(auth_client, notified_reminder):
    old_date = notified_reminder.due_date

    resp = _edit(auth_client, notified_reminder, due_date='not-a-date')

    assert b'Invalid date format' in resp.data
    assert notified_reminder.due_date == old_date
    assert notified_reminder.notification_sent is True


def test_moved_reminder_is_sent_exactly_once(auth_client, test_user, notified_reminder, monkeypatch):
    test_user.email_reminders = True
    test_user.notification_method = 'email'
    db.session.commit()
    sent = []

    def fake_send(user, title, message, reminder=None):
        sent.append(reminder.id)
        return True, None

    monkeypatch.setattr(NotificationService, 'send_notification', staticmethod(fake_send))
    reminder_id = notified_reminder.id

    process_due_reminders()
    assert sent == []

    new_date = notified_reminder.due_date + timedelta(days=3)
    _edit(auth_client, notified_reminder, due_date=new_date.isoformat())

    process_due_reminders()
    assert sent == [reminder_id]

    process_due_reminders()
    assert sent == [reminder_id]
