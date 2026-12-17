"""Tests for notes and reminders over the REST API v1."""
from datetime import date

import pytest

from app import db
from app.models import (
    Note, Reminder, User, Vehicle, REMINDER_TYPES, RECURRENCE_OPTIONS,
    ROLE_CONTRIBUTOR, ROLE_VIEWER,
)
from app.permissions import scope_for_endpoint


def _make_note(vehicle, user, content='DPF regeneration', when=date(2024, 3, 1), **fields):
    note = Note(vehicle_id=vehicle.id, user_id=user.id, content=content, date=when, **fields)
    db.session.add(note)
    db.session.commit()
    return note


def _make_reminder(vehicle, user, title='Battery warranty', due=date(2030, 1, 31),
                   reminder_type='warranty', **fields):
    reminder = Reminder(vehicle_id=vehicle.id, user_id=user.id, title=title, due_date=due,
                        reminder_type=reminder_type, **fields)
    db.session.add(reminder)
    db.session.commit()
    return reminder


@pytest.fixture
def note(test_user, sample_vehicle):
    return _make_note(sample_vehicle, test_user, title='DPF', odometer=12000)


@pytest.fixture
def reminder(test_user, sample_vehicle):
    return _make_reminder(sample_vehicle, test_user)


@pytest.fixture
def other_vehicle(admin_user):
    vehicle = Vehicle(owner_id=admin_user.id, name='Admin Car', vehicle_type='car')
    db.session.add(vehicle)
    db.session.commit()
    return vehicle


class TestNotes:
    def test_requires_api_key(self, client, sample_vehicle):
        assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}/notes').status_code == 401

    def test_create_and_read_back(self, client, api_headers, sample_vehicle, test_user):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/notes', headers=api_headers, json={
            'date': '2024-03-01', 'title': 'Battery', 'content': 'Flat: 11.5V\nJump-started',
            'odometer': 12345.6,
        })
        assert resp.status_code == 201
        created = resp.get_json()
        assert created['vehicle_id'] == sample_vehicle.id
        assert created['date'] == '2024-03-01'
        assert created['title'] == 'Battery'
        assert created['content'] == 'Flat: 11.5V\nJump-started'
        assert created['odometer'] == 12345.6
        assert db.session.get(Note, created['id']).user_id == test_user.id
        assert client.get(f"/api/v1/notes/{created['id']}", headers=api_headers).get_json() == created

    def test_title_and_odometer_are_optional(self, client, api_headers, sample_vehicle):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/notes', headers=api_headers,
                           json={'date': '2024-03-01', 'content': 'Washed'})
        assert resp.status_code == 201
        assert resp.get_json()['title'] is None
        assert resp.get_json()['odometer'] is None

    @pytest.mark.parametrize('change, field', [
        ({'date': None}, 'date'),
        ({'date': '01/03/2024'}, 'date'),
        ({'content': ''}, 'content'),
        ({'content': '   '}, 'content'),
        ({'content': 5}, 'content'),
        ({'title': 'x' * 201}, 'title'),
        ({'odometer': 'lots'}, 'odometer'),
        ({'odometer': -1}, 'odometer'),
    ])
    def test_create_rejects_bad_input(self, client, api_headers, sample_vehicle, change, field):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/notes', headers=api_headers,
                           json={'date': '2024-03-01', 'content': 'ok', **change})
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'validation_error'
        assert field in resp.get_json()['error']
        assert Note.query.count() == 0

    @pytest.mark.parametrize('body', [None, {}, ['date']])
    def test_create_needs_a_json_object(self, client, api_headers, sample_vehicle, body):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/notes', headers=api_headers, json=body)
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'invalid_request'

    def test_list_sorts_and_paginates(self, client, api_headers, sample_vehicle, test_user):
        for day in (1, 2, 3):
            _make_note(sample_vehicle, test_user, content=f'day {day}', when=date(2024, 3, day))
        url = f'/api/v1/vehicles/{sample_vehicle.id}/notes'
        data = client.get(f'{url}?limit=2', headers=api_headers).get_json()
        assert [n['content'] for n in data['notes']] == ['day 3', 'day 2']
        assert (data['count'], data['total'], data['limit'], data['offset']) == (2, 3, 2, 0)
        data = client.get(f'{url}?sort=asc&offset=1', headers=api_headers).get_json()
        assert [n['content'] for n in data['notes']] == ['day 2', 'day 3']

    def test_patch_changes_only_fields_sent(self, client, api_headers, note):
        resp = client.patch(f'/api/v1/notes/{note.id}', headers=api_headers, json={'odometer': None})
        assert resp.status_code == 200
        assert resp.get_json()['odometer'] is None
        assert resp.get_json()['title'] == 'DPF'
        assert resp.get_json()['content'] == 'DPF regeneration'

    def test_rejected_patch_changes_nothing(self, client, api_headers, note):
        resp = client.patch(f'/api/v1/notes/{note.id}', headers=api_headers,
                            json={'title': 'New', 'content': ''})
        assert resp.status_code == 400
        assert db.session.get(Note, note.id).title == 'DPF'

    def test_delete(self, client, api_headers, note):
        assert client.delete(f'/api/v1/notes/{note.id}', headers=api_headers).status_code == 200
        assert Note.query.count() == 0

    def test_other_users_notes_are_hidden(self, client, api_headers, other_vehicle, admin_user):
        other = _make_note(other_vehicle, admin_user)
        url = f'/api/v1/notes/{other.id}'
        vehicle_url = f'/api/v1/vehicles/{other_vehicle.id}/notes'
        body = {'date': '2024-03-01', 'content': 'x'}
        assert client.get(vehicle_url, headers=api_headers).status_code == 404
        assert client.post(vehicle_url, headers=api_headers, json=body).status_code == 404
        assert client.get(url, headers=api_headers).status_code == 404
        assert client.patch(url, headers=api_headers, json=body).status_code == 404
        assert client.delete(url, headers=api_headers).status_code == 404
        assert db.session.get(Note, other.id).content == 'DPF regeneration'


class TestReminders:
    BODY = {'title': 'Battery warranty', 'reminder_type': 'warranty', 'due_date': '2030-12-14'}

    def test_requires_api_key(self, client, sample_vehicle):
        assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}/reminders').status_code == 401

    def test_create_uses_form_defaults(self, client, api_headers, sample_vehicle, test_user):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/reminders',
                           headers=api_headers, json=self.BODY)
        assert resp.status_code == 201
        created = resp.get_json()
        assert {key: created[key] for key in self.BODY} == self.BODY
        assert created['recurrence'] == 'none'
        assert created['recurrence_interval'] == 1
        assert created['notify_days_before'] == 7
        assert created['is_completed'] is False
        assert created['completed_at'] is None
        assert db.session.get(Reminder, created['id']).user_id == test_user.id
        assert client.get(f"/api/v1/reminders/{created['id']}", headers=api_headers).get_json() == created

    def test_create_with_every_field(self, client, api_headers, sample_vehicle):
        body = {**self.BODY, 'description': 'Receipt in glovebox', 'recurrence': 'monthly',
                'recurrence_interval': 6, 'notify_days_before': 0}
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/reminders', headers=api_headers, json=body)
        assert resp.status_code == 201
        assert {key: resp.get_json()[key] for key in body} == body

    @pytest.mark.parametrize('change, field', [
        ({'title': ''}, 'title'),
        ({'title': 'x' * 101}, 'title'),
        ({'reminder_type': None}, 'reminder_type'),
        ({'reminder_type': 'birthday'}, 'reminder_type'),
        ({'due_date': None}, 'due_date'),
        ({'due_date': '14/12/2030'}, 'due_date'),
        ({'description': 5}, 'description'),
        ({'recurrence': 'hourly'}, 'recurrence'),
        ({'recurrence_interval': 0}, 'recurrence_interval'),
        ({'recurrence_interval': 3651}, 'recurrence_interval'),
        ({'notify_days_before': 10 ** 30}, 'notify_days_before'),
        ({'recurrence_interval': True}, 'recurrence_interval'),
        ({'notify_days_before': -1}, 'notify_days_before'),
        ({'notify_days_before': '7'}, 'notify_days_before'),
    ])
    def test_create_rejects_bad_input(self, client, api_headers, sample_vehicle, change, field):
        resp = client.post(f'/api/v1/vehicles/{sample_vehicle.id}/reminders',
                           headers=api_headers, json={**self.BODY, **change})
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'validation_error'
        assert field in resp.get_json()['error']
        assert Reminder.query.count() == 0

    def test_list_sorts_and_filters(self, client, api_headers, sample_vehicle, test_user):
        _make_reminder(sample_vehicle, test_user, title='late', due=date(2031, 1, 1))
        _make_reminder(sample_vehicle, test_user, title='early', due=date(2030, 1, 1), reminder_type='tax')
        _make_reminder(sample_vehicle, test_user, title='done', due=date(2029, 1, 1), is_completed=True)

        def titles(query=''):
            resp = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/reminders{query}', headers=api_headers)
            return [r['title'] for r in resp.get_json()['reminders']]

        assert titles() == ['done', 'early', 'late']
        assert titles('?sort=desc') == ['late', 'early', 'done']
        assert titles('?completed=false') == ['early', 'late']
        assert titles('?completed=true') == ['done']
        assert titles('?type=tax') == ['early']
        assert titles('?limit=1&offset=1') == ['early']

    def test_patch_changes_only_fields_sent(self, client, api_headers, reminder):
        resp = client.patch(f'/api/v1/reminders/{reminder.id}', headers=api_headers,
                            json={'due_date': '2031-02-01'})
        assert resp.status_code == 200
        assert resp.get_json()['due_date'] == '2031-02-01'
        assert resp.get_json()['title'] == 'Battery warranty'

    def test_new_due_date_rearms_notification(self, client, api_headers, reminder):
        reminder.notification_sent = True
        db.session.commit()
        url = f'/api/v1/reminders/{reminder.id}'

        client.patch(url, headers=api_headers, json={'title': 'Renamed', 'due_date': '2030-01-31'})
        assert db.session.get(Reminder, reminder.id).notification_sent is True

        client.patch(url, headers=api_headers, json={'due_date': '2031-02-01'})
        assert db.session.get(Reminder, reminder.id).notification_sent is False

    @pytest.mark.parametrize('kind', ['notes', 'reminders'])
    def test_negative_limit_and_offset_are_clamped(self, client, api_headers, sample_vehicle, kind):
        data = client.get(f'/api/v1/vehicles/{sample_vehicle.id}/{kind}?limit=-1&offset=-5',
                          headers=api_headers).get_json()
        assert data['limit'] == 0 and data['offset'] == 0
        assert data[kind] == []

    def test_rejected_patch_changes_nothing(self, client, api_headers, reminder):
        resp = client.patch(f'/api/v1/reminders/{reminder.id}', headers=api_headers,
                            json={'title': 'New', 'due_date': None})
        assert resp.status_code == 400
        assert db.session.get(Reminder, reminder.id).title == 'Battery warranty'

    def test_legacy_recurrence_can_be_sent_back(self, client, api_headers, sample_vehicle, test_user):
        legacy = _make_reminder(sample_vehicle, test_user, recurrence='quarterly')
        url = f'/api/v1/reminders/{legacy.id}'
        body = client.get(url, headers=api_headers).get_json()
        assert client.put(url, headers=api_headers, json=body).status_code == 200
        assert client.patch(url, headers=api_headers, json={'recurrence': 'biannual'}).status_code == 400

    def test_complete_one_off(self, client, api_headers, reminder):
        resp = client.post(f'/api/v1/reminders/{reminder.id}/complete', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['is_completed'] is True
        assert resp.get_json()['completed_at']
        assert Reminder.query.count() == 1

    def test_complete_recurring_creates_one_next_occurrence(self, client, api_headers, sample_vehicle, test_user):
        recurring = _make_reminder(sample_vehicle, test_user, recurrence='yearly')
        url = f'/api/v1/reminders/{recurring.id}/complete'
        first = client.post(url, headers=api_headers).get_json()
        following = Reminder.query.filter_by(is_completed=False).one()
        assert following.due_date == date(2031, 1, 31)

        # Retrying is harmless, even once the next occurrence is completed too.
        following.is_completed = True
        db.session.commit()
        assert client.post(url, headers=api_headers).get_json() == first
        assert Reminder.query.count() == 2

    def test_complete_at_last_representable_date(self, client, api_headers, sample_vehicle, test_user):
        last = _make_reminder(sample_vehicle, test_user, due=date(9999, 12, 31), recurrence='yearly')
        resp = client.post(f'/api/v1/reminders/{last.id}/complete', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['is_completed'] is True
        assert Reminder.query.count() == 1

    def test_uncomplete(self, client, api_headers, reminder):
        client.post(f'/api/v1/reminders/{reminder.id}/complete', headers=api_headers)
        resp = client.post(f'/api/v1/reminders/{reminder.id}/uncomplete', headers=api_headers)
        assert resp.status_code == 200
        assert resp.get_json()['is_completed'] is False
        assert resp.get_json()['completed_at'] is None

    def test_delete(self, client, api_headers, reminder):
        assert client.delete(f'/api/v1/reminders/{reminder.id}', headers=api_headers).status_code == 200
        assert Reminder.query.count() == 0

    def test_other_users_reminders_are_hidden(self, client, api_headers, other_vehicle, admin_user):
        other = _make_reminder(other_vehicle, admin_user)
        url = f'/api/v1/reminders/{other.id}'
        vehicle_url = f'/api/v1/vehicles/{other_vehicle.id}/reminders'
        assert client.get(vehicle_url, headers=api_headers).status_code == 404
        assert client.post(vehicle_url, headers=api_headers, json=self.BODY).status_code == 404
        assert client.get(url, headers=api_headers).status_code == 404
        assert client.patch(url, headers=api_headers, json={'title': 'x'}).status_code == 404
        assert client.post(f'{url}/complete', headers=api_headers).status_code == 404
        assert client.post(f'{url}/uncomplete', headers=api_headers).status_code == 404
        assert client.delete(url, headers=api_headers).status_code == 404
        assert db.session.get(Reminder, other.id).is_completed is False

    def test_reminder_types(self, client, api_headers):
        data = client.get('/api/v1/reminder-types', headers=api_headers).get_json()
        assert [item['id'] for item in data['reminder_types']] == [value for value, _ in REMINDER_TYPES]
        assert [item['id'] for item in data['recurrences']] == [value for value, _ in RECURRENCE_OPTIONS]


class TestRoles:
    @pytest.mark.parametrize('endpoint, scope', [
        *((f'api.api_{verb}_note', 'notes') for verb in ('create', 'update', 'delete')),
        *((f'api.api_{verb}_reminder', 'reminders')
          for verb in ('create', 'update', 'complete', 'uncomplete', 'delete')),
    ])
    def test_write_scopes(self, endpoint, scope):
        assert scope_for_endpoint(endpoint) == scope

    @pytest.mark.parametrize('role', [ROLE_VIEWER, ROLE_CONTRIBUTOR])
    def test_restricted_roles_can_only_read(self, client, sample_vehicle, note, reminder, role):
        user = User(username='restricted', email='restricted@example.com', role=role)
        user.set_password('TestPass123!')
        db.session.add(user)
        sample_vehicle.shared_users.append(user)
        headers = {'X-API-Key': user.generate_api_key()}
        db.session.commit()

        for url in (f'/api/v1/vehicles/{sample_vehicle.id}/notes', f'/api/v1/notes/{note.id}',
                    f'/api/v1/vehicles/{sample_vehicle.id}/reminders', f'/api/v1/reminders/{reminder.id}'):
            assert client.get(url, headers=headers).status_code == 200, url

        for method, url in [
            ('post', f'/api/v1/vehicles/{sample_vehicle.id}/notes'),
            ('patch', f'/api/v1/notes/{note.id}'),
            ('delete', f'/api/v1/notes/{note.id}'),
            ('post', f'/api/v1/vehicles/{sample_vehicle.id}/reminders'),
            ('patch', f'/api/v1/reminders/{reminder.id}'),
            ('post', f'/api/v1/reminders/{reminder.id}/complete'),
            ('post', f'/api/v1/reminders/{reminder.id}/uncomplete'),
            ('delete', f'/api/v1/reminders/{reminder.id}'),
        ]:
            resp = getattr(client, method)(url, headers=headers, json={'title': 'x'})
            assert resp.status_code == 403, (method, url)
            assert resp.get_json()['code'] == 'permission_denied'

    @pytest.mark.parametrize('bearer', ['bearer not-a-key', 'bearer '])
    def test_mismatched_headers_cannot_bypass_role(self, client, sample_vehicle, note, bearer):
        """The guard and the handler must resolve the same key from one request."""
        user = User(username='viewer2', email='viewer2@example.com', role=ROLE_VIEWER)
        user.set_password('TestPass123!')
        db.session.add(user)
        sample_vehicle.shared_users.append(user)
        headers = {'Authorization': bearer, 'X-API-Key': user.generate_api_key()}
        db.session.commit()

        resp = client.delete(f'/api/v1/notes/{note.id}', headers=headers)
        assert resp.status_code in (401, 403)
        assert db.session.get(Note, note.id) is not None

    def test_lowercase_bearer_is_accepted(self, client, test_user, sample_vehicle):
        headers = {'Authorization': f'bearer {test_user.generate_api_key()}'}
        db.session.commit()
        assert client.get(f'/api/v1/vehicles/{sample_vehicle.id}/notes', headers=headers).status_code == 200


def test_docs_page_covers_notes_and_reminders(auth_client):
    page = auth_client.get('/api/docs').get_data(as_text=True)
    assert 'id="notes"' in page and 'id="reminders"' in page
    for value, _label in REMINDER_TYPES:
        assert f'>{value}</code>' in page
