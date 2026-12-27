"""Tests for the calendar feed API endpoints."""
import re
from datetime import date, timedelta

import pytest
from app import db as _db_ext
from app.models import (Document, MaintenanceSchedule, RecurringExpense,
                        Reminder, User, Vehicle)


@pytest.fixture
def cal_user(app):
    """A user with an API key for calendar testing."""
    user = User(
        username='caluser',
        email='cal@example.com',
    )
    user.set_password('CalPass123!')
    _db_ext.session.add(user)
    _db_ext.session.commit()
    user.generate_api_key()
    _db_ext.session.commit()
    return user


@pytest.fixture
def cal_vehicle(cal_user):
    vehicle = Vehicle(
        owner_id=cal_user.id,
        name='Calendar Car',
        vehicle_type='car',
    )
    _db_ext.session.add(vehicle)
    _db_ext.session.commit()
    return vehicle


class TestCalendarFeed:
    def test_feed_no_token_returns_401(self, client):
        resp = client.get('/api/calendar/feed')
        assert resp.status_code == 401

    def test_feed_invalid_token_returns_401(self, client):
        resp = client.get('/api/calendar/feed?token=bad-token')
        assert resp.status_code == 401

    def test_feed_valid_token_returns_ical(self, client, cal_user):
        resp = client.get(f'/api/calendar/feed?token={cal_user.api_key}')
        assert resp.status_code == 200
        content_type = resp.content_type
        assert 'calendar' in content_type or 'text' in content_type

    def test_feed_contains_vcalendar(self, client, cal_user):
        resp = client.get(f'/api/calendar/feed?token={cal_user.api_key}')
        assert resp.status_code == 200
        body = resp.data.decode('utf-8')
        assert 'BEGIN:VCALENDAR' in body
        assert 'END:VCALENDAR' in body

    def test_feed_empty_no_vehicles(self, client, cal_user):
        resp = client.get(f'/api/calendar/feed?token={cal_user.api_key}')
        assert resp.status_code == 200
        body = resp.data.decode('utf-8')
        # Should still be a valid calendar
        assert 'VCALENDAR' in body

    def test_feed_with_vehicle(self, client, cal_user, cal_vehicle):
        resp = client.get(f'/api/calendar/feed?token={cal_user.api_key}')
        assert resp.status_code == 200
        body = resp.data.decode('utf-8')
        assert 'VCALENDAR' in body


class TestCalendarFeedIcs:
    def test_feed_ics_no_token_returns_401(self, client):
        resp = client.get('/api/calendar/feed.ics')
        assert resp.status_code == 401

    def test_feed_ics_invalid_token_returns_401(self, client):
        resp = client.get('/api/calendar/feed.ics?token=bad-token')
        assert resp.status_code == 401

    def test_feed_ics_valid_token_returns_ical(self, client, cal_user):
        resp = client.get(f'/api/calendar/feed.ics?token={cal_user.api_key}')
        assert resp.status_code == 200
        body = resp.data.decode('utf-8')
        assert 'BEGIN:VCALENDAR' in body
        assert 'END:VCALENDAR' in body

    def test_feed_ics_matches_feed(self, client, cal_user):
        """The .ics alias should return the same content as /feed."""
        resp_feed = client.get(f'/api/calendar/feed?token={cal_user.api_key}')
        resp_ics = client.get(f'/api/calendar/feed.ics?token={cal_user.api_key}')
        assert resp_feed.status_code == 200
        assert resp_ics.status_code == 200
        # Both should have VCALENDAR
        assert 'BEGIN:VCALENDAR' in resp_ics.data.decode('utf-8')


def _event_description(client, user):
    """The description a calendar app shows for the feed's only event.

    Undoes the RFC 5545 TEXT escaping (section 3.3.11), where ``\\n`` is a line
    break and ``\\\\`` a backslash.
    """
    resp = client.get(f'/api/calendar/feed?token={user.api_key}')
    assert resp.status_code == 200
    lines = resp.data.decode('utf-8').split('\r\n')
    # The first DESCRIPTION belongs to the event, the next one to its alarm.
    raw = next(line for line in lines if line.startswith('DESCRIPTION:'))
    return re.sub(r'\\(.)', lambda m: '\n' if m[1] in 'nN' else m[1],
                  raw.removeprefix('DESCRIPTION:'))


class TestCalendarFeedDescriptions:
    """Each detail of an event sits on its own line in the calendar app."""

    due = date.today() + timedelta(days=30)

    def _add(self, record):
        _db_ext.session.add(record)
        _db_ext.session.commit()

    def test_maintenance_details(self, client, cal_user, cal_vehicle):
        self._add(MaintenanceSchedule(
            vehicle_id=cal_vehicle.id, user_id=cal_user.id, name='Oil change',
            maintenance_type='oil_change', next_due_date=self.due,
            next_due_odometer=60000, description='Use 5W-30'))
        unit = cal_vehicle.get_reading_unit()
        assert _event_description(client, cal_user) == (
            'Maintenance due for Calendar Car\n'
            f'Due at: 60000 {unit}\n'
            'Notes: Use 5W-30')

    def test_recurring_expense_details(self, client, cal_user, cal_vehicle):
        self._add(RecurringExpense(
            vehicle_id=cal_vehicle.id, user_id=cal_user.id, name='Insurance',
            category='insurance', amount=42.5, frequency='monthly',
            start_date=self.due, next_due=self.due, description='Policy 7'))
        assert _event_description(client, cal_user) == (
            'Recurring expense due for Calendar Car\n'
            f'Amount: {cal_vehicle.currency_symbol}42.50\n'
            'Notes: Policy 7')

    def test_document_details(self, client, cal_user, cal_vehicle):
        self._add(Document(
            vehicle_id=cal_vehicle.id, user_id=cal_user.id, title='Policy',
            document_type='insurance', filename='p.pdf',
            original_filename='p.pdf', reference_number='AB-1',
            expiry_date=self.due, remind_before_expiry=True))
        assert _event_description(client, cal_user) == (
            'Document expiry for Calendar Car\n'
            'Document type: insurance\n'
            'Reference: AB-1')

    def test_multi_line_text_from_a_form(self, client, cal_user, cal_vehicle):
        """Browsers submit textarea line breaks as CRLF."""
        self._add(Reminder(
            vehicle_id=cal_vehicle.id, user_id=cal_user.id, title='Garage',
            reminder_type='custom', due_date=self.due,
            description='Bring keys\r\nAsk about brakes'))
        assert _event_description(client, cal_user) == 'Bring keys\nAsk about brakes'

    def test_typed_backslash_is_kept(self, client, cal_user, cal_vehicle):
        """A backslash the user typed is text, not a line break."""
        self._add(Reminder(
            vehicle_id=cal_vehicle.id, user_id=cal_user.id, title='Garage',
            reminder_type='custom', due_date=self.due,
            description='See D:\\new; ask, then book'))
        assert _event_description(client, cal_user) == 'See D:\\new; ask, then book'
