"""Regression checks for stable API identities and notification hand-offs."""
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
import sqlalchemy as sa

from app import db
from app.models import Reminder
from app.services.reminder_processor import process_due_reminders


@pytest.mark.parametrize('kind,body', [
    ('notes', {'date':'2026-12-22','content':'Original'}),
    ('reminders', {'title':'Original','reminder_type':'custom','due_date':'2026-12-22'}),
])
def test_deleted_resource_id_is_not_reused(client, api_headers, sample_vehicle, kind, body):
    collection=f'/api/v1/vehicles/{sample_vehicle.id}/{kind}'
    original=client.post(collection,headers=api_headers,json=body).json
    old_url=f'/api/v1/{kind}/{original["id"]}'
    assert client.delete(old_url,headers=api_headers).status_code==200
    replacement=client.post(collection,headers=api_headers,json=body).json
    assert replacement['id']!=original['id']
    assert client.delete(old_url,headers=api_headers).status_code==404
    assert client.get(f'/api/v1/{kind}/{replacement["id"]}',headers=api_headers).status_code==200


def test_huge_note_odometer_is_a_validation_error(client, api_headers, sample_vehicle):
    response=client.post(f'/api/v1/vehicles/{sample_vehicle.id}/notes',headers=api_headers,
                         json={'date':'2026-12-22','content':'Test','odometer':10**400})
    assert response.status_code==400
    assert response.json['code']=='validation_error'


def test_completion_timestamp_has_utc_offset(client, api_headers, sample_vehicle):
    reminder=client.post(f'/api/v1/vehicles/{sample_vehicle.id}/reminders',headers=api_headers,
                         json={'title':'Test','reminder_type':'custom','due_date':'2026-12-22'}).json
    result=client.post(f'/api/v1/reminders/{reminder["id"]}/complete',headers=api_headers).json
    assert datetime.fromisoformat(result['completed_at']).utcoffset()==timedelta(0)


def _reminder(user, vehicle, title):
    user.email_reminders=True
    user.notification_method='email'
    reminder=Reminder(user_id=user.id,vehicle_id=vehicle.id,title=title,
                      due_date=date.today(),reminder_type='custom',notify_days_before=0)
    db.session.add(reminder)
    db.session.commit()
    return reminder


def test_reschedule_during_send_retains_pending_notification(test_user,sample_vehicle):
    reminder=_reminder(test_user,sample_vehicle,'Rescheduled')
    reminder_id=reminder.id
    tomorrow=date.today()+timedelta(days=1)
    def send(*args,**kwargs):
        with db.engine.begin() as connection:
            connection.execute(sa.update(Reminder).where(Reminder.id==reminder_id)
                               .values(due_date=tomorrow,notification_sent=False))
        return True,None
    with patch('app.services.reminder_processor.NotificationService.send_notification',side_effect=send):
        process_due_reminders()
    db.session.expire_all()
    row=db.session.get(Reminder,reminder_id)
    assert row.due_date==tomorrow
    assert row.notification_sent is False


def test_delete_during_send_does_not_stop_later_notifications(test_user,sample_vehicle):
    first=_reminder(test_user,sample_vehicle,'Deleted during send')
    second=_reminder(test_user,sample_vehicle,'Later reminder')
    first_id,second_id=first.id,second.id
    sent=[]
    def send(*args,**kwargs):
        row=kwargs['reminder']
        sent.append(row.id)
        if row.id==first_id:
            with db.engine.begin() as connection:
                connection.execute(sa.delete(Reminder).where(Reminder.id==first_id))
        return True,None
    with patch('app.services.reminder_processor.NotificationService.send_notification',side_effect=send):
        result=process_due_reminders()
    assert second_id in sent
    assert result['failed']==0
    assert db.session.get(Reminder,second_id).notification_sent is True


@pytest.mark.parametrize('sender_raises', [False, True])
def test_deleted_queued_reminder_does_not_stop_run(test_user, sample_vehicle, sender_raises):
    first = _reminder(test_user, sample_vehicle, 'First')
    deleted = _reminder(test_user, sample_vehicle, 'Deleted before delivery')
    last = _reminder(test_user, sample_vehicle, 'Last')
    first_id, deleted_id, last_id = first.id, deleted.id, last.id
    sent = []

    def send(*args, **kwargs):
        reminder_id = kwargs['reminder'].id
        sent.append(reminder_id)
        if reminder_id == first_id:
            with db.engine.begin() as connection:
                connection.execute(sa.delete(Reminder).where(Reminder.id == deleted_id))
            if sender_raises:
                raise RuntimeError('Delivery failed')
        return True, None

    with patch('app.services.reminder_processor.NotificationService.send_notification', side_effect=send):
        result = process_due_reminders()
    assert last_id in sent
    assert deleted_id not in sent
    assert result['skipped'] == 1
    assert result['failed'] == int(sender_raises)
    assert db.session.get(Reminder, last_id).notification_sent is True
