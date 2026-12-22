"""Tests for when the reminder processor sends notifications."""
from datetime import date, timedelta
from unittest.mock import patch

from app import db
from app.models import Reminder
from app.services.reminder_processor import process_due_reminders


def _sent_titles(user, vehicle, *reminders):
    user.email_reminders = True
    user.notification_method = 'email'
    for title, due, lead in reminders:
        db.session.add(Reminder(vehicle_id=vehicle.id, user_id=user.id, title=title, due_date=due,
                                reminder_type='custom', notify_days_before=lead))
    db.session.commit()
    with patch('app.services.reminder_processor.NotificationService.send_notification',
               return_value=(True, None)) as send:
        process_due_reminders()
    return [call.kwargs['reminder'].title for call in send.call_args_list]


def test_sends_from_the_lead_time_onwards(test_user, sample_vehicle):
    today = date.today()
    assert _sent_titles(
        test_user, sample_vehicle,
        ('early', today + timedelta(days=8), 7),
        ('first day', today + timedelta(days=7), 7),
        ('overdue', today - timedelta(days=1), 7),
    ) == ['first day', 'overdue']


def test_extreme_values_do_not_stop_other_notifications(test_user, sample_vehicle):
    assert 'normal' in _sent_titles(
        test_user, sample_vehicle,
        ('huge lead', date.today(), 10 ** 9),
        ('ancient', date(1, 1, 1), 7),
        ('normal', date.today(), 7),
    )


def test_zero_day_lead_time_does_not_notify_early(test_user, sample_vehicle):
    today = date.today()
    test_user.reminder_days_before = 7
    assert _sent_titles(
        test_user, sample_vehicle,
        ('tomorrow', today + timedelta(days=1), 0),
        ('today', today, 0),
    ) == ['today']
