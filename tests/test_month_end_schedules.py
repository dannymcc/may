"""Month-end anchoring for date-based schedules.

``relativedelta(months=n)`` clamps to the target month's last day, which is
correct for February but used to be sticky: a monthly expense starting on
31 January came due on 28 February and then on the 28th of every later month,
and a yearly schedule started on 29 February never returned to the 29th.
"""
from datetime import date

import pytest

from app import db
from app.models import MaintenanceSchedule, RecurringExpense
from app.services.recurring_processor import generate_expense_for_period


def _recurring(test_user, sample_vehicle, **overrides):
    fields = dict(
        vehicle_id=sample_vehicle.id,
        user_id=test_user.id,
        name='Water bill',
        category='utilities',
        amount=42.0,
        frequency='monthly',
        start_date=date(2026, 1, 31),
        next_due=date(2026, 1, 31),
        auto_create=True,
        is_active=True,
    )
    fields.update(overrides)
    recurring = RecurringExpense(**fields)
    db.session.add(recurring)
    db.session.commit()
    return recurring


def _advance(recurring, periods):
    """Walk the schedule forward ``periods`` times, as the processor does."""
    dates = []
    for _ in range(periods):
        recurring.calculate_next_due()
        dates.append(recurring.next_due)
        recurring.last_generated = recurring.next_due
    return dates


class TestRecurringMonthEnd:
    def test_monthly_on_the_31st_keeps_the_last_day(self, app, test_user, sample_vehicle):
        recurring = _recurring(test_user, sample_vehicle)

        assert _advance(recurring, 4) == [
            date(2026, 2, 28),
            date(2026, 3, 31),
            date(2026, 4, 30),
            date(2026, 5, 31),
        ]

    def test_monthly_mid_month_is_unchanged(self, app, test_user, sample_vehicle):
        recurring = _recurring(
            test_user, sample_vehicle,
            start_date=date(2026, 1, 15), next_due=date(2026, 1, 15),
        )

        assert _advance(recurring, 3) == [
            date(2026, 2, 15),
            date(2026, 3, 15),
            date(2026, 4, 15),
        ]

    def test_monthly_on_the_30th_keeps_the_30th(self, app, test_user, sample_vehicle):
        recurring = _recurring(
            test_user, sample_vehicle,
            start_date=date(2026, 1, 30), next_due=date(2026, 1, 30),
        )

        assert _advance(recurring, 3) == [
            date(2026, 2, 28),
            date(2026, 3, 30),
            date(2026, 4, 30),
        ]

    def test_quarterly_on_the_30th(self, app, test_user, sample_vehicle):
        recurring = _recurring(
            test_user, sample_vehicle, frequency='quarterly',
            start_date=date(2026, 11, 30), next_due=date(2026, 11, 30),
        )

        assert _advance(recurring, 3) == [
            date(2027, 2, 28),
            date(2027, 5, 30),
            date(2027, 8, 30),
        ]

    def test_monthly_from_28_february_stays_on_the_28th(self, app, test_user, sample_vehicle):
        """The last day of a short month is not a month-end anchor.

        A bill started on 28 February is due on the 28th, not on the 31st of
        the months that have one.
        """
        recurring = _recurring(
            test_user, sample_vehicle,
            start_date=date(2027, 2, 28), next_due=date(2027, 2, 28),
        )

        assert _advance(recurring, 3) == [
            date(2027, 3, 28),
            date(2027, 4, 28),
            date(2027, 5, 28),
        ]

    def test_yearly_on_29_february_returns_in_a_leap_year(self, app, test_user, sample_vehicle):
        recurring = _recurring(
            test_user, sample_vehicle, frequency='yearly',
            start_date=date(2024, 2, 29), next_due=date(2024, 2, 29),
        )

        assert _advance(recurring, 5) == [
            date(2025, 2, 28),
            date(2026, 2, 28),
            date(2027, 2, 28),
            date(2028, 2, 29),
            date(2029, 2, 28),
        ]

    def test_generated_expenses_follow_the_same_dates(self, app, test_user, sample_vehicle):
        recurring = _recurring(test_user, sample_vehicle)

        generate_expense_for_period(recurring, on_date=date(2026, 1, 31))
        assert recurring.next_due == date(2026, 2, 28)

        generate_expense_for_period(recurring, on_date=date(2026, 2, 28))
        assert recurring.next_due == date(2026, 3, 31)

    def test_end_date_still_deactivates(self, app, test_user, sample_vehicle):
        recurring = _recurring(test_user, sample_vehicle, end_date=date(2026, 2, 27))

        recurring.calculate_next_due()

        assert recurring.next_due == date(2026, 2, 28)
        assert recurring.is_active is False


class TestMaintenanceMonthEnd:
    def _schedule(self, test_user, sample_vehicle, **overrides):
        fields = dict(
            vehicle_id=sample_vehicle.id,
            user_id=test_user.id,
            name='Annual service',
            maintenance_type='service',
            interval_months=1,
            last_performed_date=date(2026, 1, 31),
        )
        fields.update(overrides)
        schedule = MaintenanceSchedule(**fields)
        db.session.add(schedule)
        db.session.commit()
        return schedule

    def test_monthly_service_is_due_a_month_after_it_was_done(self, app, test_user, sample_vehicle):
        """A maintenance schedule counts from the day the work was done.

        It keeps no start date of its own, so a service done on 28 February
        is next due on 28 March rather than being pushed to month end.
        """
        schedule = self._schedule(test_user, sample_vehicle)

        schedule.calculate_next_due()
        assert schedule.next_due_date == date(2026, 2, 28)

        schedule.last_performed_date = schedule.next_due_date
        schedule.calculate_next_due()
        assert schedule.next_due_date == date(2026, 3, 28)

    def test_yearly_service_returns_to_29_february(self, app, test_user, sample_vehicle):
        schedule = self._schedule(
            test_user, sample_vehicle,
            interval_months=12, last_performed_date=date(2024, 2, 29),
        )

        schedule.calculate_next_due()
        assert schedule.next_due_date == date(2025, 2, 28)

        schedule.last_performed_date = schedule.next_due_date
        schedule.calculate_next_due()
        assert schedule.next_due_date == date(2026, 2, 28)


class TestMaintenanceNewRoute:
    def test_no_last_performed_anchors_on_today(self, auth_client, sample_vehicle, monkeypatch):
        """Creating a schedule without a service date follows the same rule.

        Today is frozen on the last day of a short month: adding a month to
        28 February lands on 28 March, not on month end.
        """

        class FrozenDate(date):
            @classmethod
            def today(cls):
                return date(2026, 2, 28)

        monkeypatch.setattr('app.routes.maintenance.date', FrozenDate)

        resp = auth_client.post('/maintenance/new', data={
            'vehicle_id': str(sample_vehicle.id),
            'name': 'Brake fluid',
            'maintenance_type': 'brake_fluid',
            'interval_months': '1',
        }, follow_redirects=True)

        assert resp.status_code == 200
        schedule = MaintenanceSchedule.query.filter_by(name='Brake fluid').first()
        assert schedule is not None
        assert schedule.next_due_date == date(2026, 3, 28)


@pytest.mark.parametrize('base, months, expected', [
    (date(2026, 1, 31), 1, date(2026, 2, 28)),
    (date(2026, 2, 28), 1, date(2026, 3, 28)),
    (date(2026, 3, 31), 1, date(2026, 4, 30)),
    (date(2026, 12, 31), 1, date(2027, 1, 31)),
    (date(2026, 1, 15), 1, date(2026, 2, 15)),
    (date(2026, 1, 31), 12, date(2027, 1, 31)),
])
def test_add_months_keeping_month_end(app, base, months, expected):
    from app.models import _add_months_keeping_month_end

    assert _add_months_keeping_month_end(base, months) == expected


def test_anchor_restores_the_day_after_a_short_month(app):
    from app.models import _add_months_keeping_month_end

    assert _add_months_keeping_month_end(
        date(2026, 2, 28), 1, anchor=date(2026, 1, 31)) == date(2026, 3, 31)
    assert _add_months_keeping_month_end(
        date(2026, 2, 28), 1, anchor=date(2026, 1, 30)) == date(2026, 3, 30)
