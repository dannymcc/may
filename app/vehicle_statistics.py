"""Period statistics for one vehicle: the figures behind its Statistics page.

Everything here reads what the user already logged and reuses the vehicle's
own rules for consumption (full-tank spans, missed fill-ups, bi-fuel
attribution), so the Statistics page and the vehicle page never disagree
about the same span. Distances stay in the vehicle's own reading unit (or
engine hours); money stays in the account currency.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from flask_babel import gettext as _

from app.models import (EXPENSE_CATEGORIES, ChargingSession, Expense, FuelLog,
                        fuel_type_label)

# Days in an average month and year, for the distance estimates.
DAYS_PER_MONTH = 30.44
DAYS_PER_YEAR = 365.25

# Chart colour slot per cost group. A group keeps its slot whatever the
# period shows, so a colour always means the same kind of cost; every
# category without a slot of its own is charted together as "Other".
COST_SLOTS = {
    'fuel': 1, 'charging': 2, 'maintenance': 3, 'repairs': 4,
    'parts': 5, 'tires': 6, 'insurance': 7,
}
OTHER_SLOT = 8


@dataclass
class Period:
    """The date range the page covers, and how the user picked it."""
    key: str
    start: date
    end: date

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def contains(self, day):
        return self.start <= day <= self.end


def resolve_period(args, first_day, today):
    """Turn the ``period`` (and ``from``/``to``) query arguments into a Period.

    ``all`` (the default) runs from the first logged entry, ``12m`` covers the
    last 365 days, ``ytd`` this calendar year so far, a four-digit year that
    year, and ``custom`` the ISO dates in ``from`` and ``to``. An unusable value falls back to
    ``all``. No period ends after today or starts before the first entry.
    """
    key = args.get('period', 'all')
    start, end = first_day, today
    if key == '12m':
        start = today - timedelta(days=365)
    elif key == 'ytd':
        start = date(today.year, 1, 1)
    elif key.isdigit() and len(key) == 4 and int(key) >= 1:
        start, end = date(int(key), 1, 1), date(int(key), 12, 31)
    elif key == 'custom':
        try:
            start = date.fromisoformat(args.get('from', ''))
            end = date.fromisoformat(args.get('to', ''))
        except ValueError:
            key = 'all'
        else:
            if start > end:
                start, end = end, start
    else:
        key = 'all'
    start = max(start, first_day)
    end = max(min(end, today), start)
    return Period(key, start, end)


def summary(values, average=None):
    """Average, lowest, highest and most recent of ``values`` (in order).

    ``average`` replaces the plain mean where a weighted one is the honest
    figure, such as consumption over all spans. None when there are no values.
    """
    values = [value for value in values if value is not None]
    if not values:
        return None
    return {
        'avg': average if average is not None else sum(values) / len(values),
        'min': min(values),
        'max': max(values),
        'last': values[-1],
    }


class ReadingTimeline:
    """The vehicle's reading on any day, interpolated between logged readings."""

    def __init__(self, dated):
        points = {}
        for day, reading in dated:
            points[day] = max(points.get(day, reading), reading)
        self.points = []
        for day, reading in sorted(points.items()):
            # A reading below an earlier one is a typo or a reset; skipping it
            # keeps the distance in any period from going negative.
            if not self.points or reading >= self.points[-1][1]:
                self.points.append((day, reading))

    def at(self, day):
        points = self.points
        if not points:
            return None
        if day <= points[0][0]:
            return points[0][1]
        if day >= points[-1][0]:
            return points[-1][1]
        for (day0, value0), (day1, value1) in zip(points, points[1:]):
            if day0 <= day <= day1:
                span = (day1 - day0).days
                return value0 if span == 0 else value0 + (value1 - value0) * (day - day0).days / span
        return points[-1][1]

    def distance(self, start, end):
        """Distance covered from the start of ``start`` to the end of ``end``."""
        if not self.points:
            return 0.0
        return max(0.0, self.at(end) - self.at(start - timedelta(days=1)))


def month_keys(start, end):
    keys = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        keys.append(f'{year}-{month:02d}')
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return keys


def month_end(key):
    year, month = int(key[:4]), int(key[5:7])
    first_of_next = date(year + (month == 12), month % 12 + 1, 1)
    return first_of_next - timedelta(days=1)


def _per(value, divisor):
    return value / divisor if divisor else None


def _first_day(vehicle, today):
    days = [row[0] for row in vehicle.fuel_logs.with_entities(FuelLog.date).all()]
    days += [row[0] for row in vehicle.expenses.with_entities(Expense.date).all()]
    days += [row[0] for row in vehicle.charging_sessions.with_entities(ChargingSession.date).all()]
    days += [day for day, _reading in vehicle.get_dated_readings()]
    days = [day for day in days if day is not None]
    return min(days) if days else None


def _fuel_section(vehicle, user, fuel_type, period, distance):
    """Fill-up and consumption figures for one fuel the vehicle burns."""
    consumption_unit = vehicle.get_consumption_unit() or user.consumption_unit
    logs = vehicle.fuel_logs.filter(
        FuelLog.effective_fuel_type_filter(fuel_type, vehicle.fuel_type)
    ).order_by(FuelLog.date, FuelLog.odometer, FuelLog.id).all()
    in_period = [log for log in logs if period.contains(log.date)]

    spans = [span for span in (vehicle.get_consumption_spans(fuel_type) or [])
             if period.contains(span['date'])]
    span_values = [vehicle.consumption_figure(span['distance'], span['fuel'],
                                              consumption_unit, user.volume_unit)
                   for span in spans]
    average = vehicle.consumption_figure(sum(span['distance'] for span in spans),
                                         sum(span['fuel'] for span in spans),
                                         consumption_unit, user.volume_unit)

    gap_days, gap_distance = [], []
    for previous, log in zip(logs, logs[1:]):
        if not period.contains(log.date):
            continue
        gap_days.append((log.date - previous.date).days)
        if log.has_recorded_odometer and previous.has_recorded_odometer:
            gap_distance.append(log.odometer - previous.odometer)

    volume = sum(log.volume or 0 for log in in_period)
    cost = sum(log.total_cost or 0 for log in in_period)
    priced = [log for log in in_period if log.volume and log.total_cost]
    priced_volume = sum(log.volume for log in priced)
    average_price = _per(sum(log.total_cost for log in priced), priced_volume)

    return {
        'fuel_type': fuel_type,
        'label': fuel_type_label(fuel_type),
        'consumption_unit': consumption_unit,
        'rows': {
            'consumption': summary(span_values, average),
            'price': summary([log.price_per_unit for log in in_period], average_price),
            'days_between': summary(gap_days),
            'distance_between': summary(gap_distance),
            'volume': summary([log.volume for log in in_period]),
            'cost': summary([log.total_cost for log in in_period]),
        },
        'fill_ups': len(in_period),
        'full': sum(1 for log in in_period if log.is_full_tank),
        'missed': sum(1 for log in in_period if log.is_missed),
        'volume': volume,
        'cost': cost,
        'cost_per_day': cost / period.days,
        'cost_per_distance': _per(cost, distance),
        'consumption_chart': [
            {'date': span['date'].isoformat(), 'value': round(value, 3)}
            for span, value in zip(spans, span_values) if value is not None],
        'price_chart': [
            {'date': log.date.isoformat(), 'value': log.price_per_unit}
            for log in in_period if log.price_per_unit],
        'stations': _stations(in_period),
    }


def _stations(logs):
    groups = {}
    for log in logs:
        name = (log.station or '').strip()
        groups.setdefault(name, []).append(log)
    rows = []
    for name, group in groups.items():
        volume = sum(log.volume or 0 for log in group)
        cost = sum(log.total_cost or 0 for log in group)
        rows.append({'name': name, 'fill_ups': len(group), 'volume': volume, 'cost': cost,
                     'average_price': _per(cost, volume)})
    return sorted(rows, key=lambda row: (-row['fill_ups'], row['name']))


def _cost_entries(vehicle):
    """Every dated cost as (day, group key, label, amount)."""
    labels = dict(EXPENSE_CATEGORIES)
    entries = [(log.date, 'fuel', _('Fuel'), log.total_cost)
               for log in vehicle.fuel_logs.all() if log.total_cost]
    entries += [(session.date, 'charging', _('Charging'), session.total_cost)
                for session in vehicle.charging_sessions.all() if session.total_cost]
    entries += [(expense.date, expense.category,
                 str(labels.get(expense.category) or (expense.category or '').title()), expense.cost)
                for expense in vehicle.expenses.all() if expense.cost]
    return sorted(entries, key=lambda entry: entry[0])


def _cost_section(vehicle, period, distance, entries):
    in_period = [entry for entry in entries if period.contains(entry[0])]
    total = sum(entry[3] for entry in in_period)

    groups = {}
    for _day, key, label, amount in in_period:
        group = groups.setdefault(key, {'key': key, 'label': label, 'total': 0.0})
        group['total'] += amount
    breakdown = sorted(groups.values(), key=lambda group: -group['total'])
    for group in breakdown:
        group['slot'] = COST_SLOTS.get(group['key'], OTHER_SLOT)
        group['share'] = _per(group['total'] * 100, total)
        group['per_day'] = group['total'] / period.days
        group['per_distance'] = _per(group['total'], distance)

    months = month_keys(period.start, period.end)
    index = {key: position for position, key in enumerate(months)}
    series = {}
    for day, key, label, amount in in_period:
        slot = COST_SLOTS.get(key, OTHER_SLOT)
        name = label if slot != OTHER_SLOT else str(dict(EXPENSE_CATEGORIES)['other'])
        row = series.setdefault(slot, {'slot': slot, 'label': name, 'values': [0.0] * len(months)})
        row['values'][index[day.strftime('%Y-%m')]] += amount
    for row in series.values():
        row['values'] = [round(value, 2) for value in row['values']]

    cumulative, running = {}, 0.0
    for day, _key, _label, amount in in_period:
        running += amount
        cumulative[day.isoformat()] = round(running, 2)

    biggest = sorted((expense for expense in vehicle.expenses.all()
                      if expense.cost and period.contains(expense.date)),
                     key=lambda expense: -expense.cost)[:10]

    return {
        'total': total,
        'fuel': groups.get('fuel', {}).get('total', 0.0),
        'charging': groups.get('charging', {}).get('total', 0.0),
        'per_day': total / period.days,
        'per_distance': _per(total, distance),
        'per_month': _per(total, len(months)),
        'breakdown': breakdown,
        'months': months,
        'monthly_series': [series[slot] for slot in sorted(series)],
        'monthly_totals': [round(sum(row['values'][position] for row in series.values()), 2)
                           for position in range(len(months))],
        'cumulative': [{'date': day, 'value': value} for day, value in cumulative.items()],
        'biggest_expenses': biggest,
    }


def _distance_section(timeline, period):
    distance = timeline.distance(period.start, period.end)
    measured_days = None
    if timeline.points:
        first = max(period.start, timeline.points[0][0])
        last = min(period.end, timeline.points[-1][0])
        measured_days = max((last - first).days, 1)
    per_day = _per(distance, measured_days)
    months = month_keys(period.start, period.end)
    monthly = []
    for key in months:
        first_of_month = max(date(int(key[:4]), int(key[5:7]), 1), period.start)
        monthly.append(round(timeline.distance(first_of_month, min(month_end(key), period.end)), 1))
    return {
        'distance': distance,
        'start_reading': timeline.at(period.start),
        'end_reading': timeline.at(period.end),
        'per_day': per_day,
        'per_month': per_day * DAYS_PER_MONTH if per_day is not None else None,
        'per_year': per_day * DAYS_PER_YEAR if per_day is not None else None,
        'monthly': monthly,
        'readings': [{'date': day.isoformat(), 'value': reading}
                     for day, reading in timeline.points if period.contains(day)],
    }


def _years(vehicle, user, timeline, entries, first_day, today):
    """One row per calendar year, independent of the selected period."""
    fuel_type = vehicle.get_primary_fuel_type() if vehicle.uses_fuel() else None
    consumption_unit = vehicle.get_consumption_unit() or user.consumption_unit
    spans = vehicle.get_consumption_spans(fuel_type) if fuel_type else None
    # Volume and price follow the primary fuel only, as the consumption
    # column does: a diesel's AdBlue litres would skew both (#319).
    primary_logs = vehicle.fuel_logs.filter(
        FuelLog.effective_fuel_type_filter(fuel_type, vehicle.fuel_type)
    ).all() if fuel_type else []
    rows = []
    for year in range(first_day.year, today.year + 1):
        period = Period(str(year), max(date(year, 1, 1), first_day), min(date(year, 12, 31), today))
        distance = timeline.distance(period.start, period.end)
        year_spans = [span for span in spans or [] if period.contains(span['date'])]
        fuel_logs = [log for log in primary_logs if period.contains(log.date)]
        fuel_cost = sum(entry[3] for entry in entries
                        if entry[1] == 'fuel' and period.contains(entry[0]))
        total = sum(entry[3] for entry in entries if period.contains(entry[0]))
        volume = sum(log.volume or 0 for log in fuel_logs)
        priced = [log for log in fuel_logs if log.volume and log.total_cost]
        rows.append({
            'year': year,
            'distance': distance,
            'volume': volume,
            'consumption': vehicle.consumption_figure(
                sum(span['distance'] for span in year_spans),
                sum(span['fuel'] for span in year_spans),
                consumption_unit, user.volume_unit) if year_spans else None,
            'average_price': _per(sum(log.total_cost for log in priced),
                                  sum(log.volume for log in priced)),
            'fuel_cost': fuel_cost,
            'other_cost': total - fuel_cost,
            'total': total,
            'per_distance': _per(total, distance),
        })
    return rows


def build_statistics(vehicle, user, args, today=None):
    """Everything the Statistics page shows for ``vehicle`` over the chosen period.

    Returns None when nothing has been logged yet.
    """
    today = today or date.today()
    first_day = _first_day(vehicle, today)
    if first_day is None:
        return None
    period = resolve_period(args, min(first_day, today), today)
    timeline = ReadingTimeline(vehicle.get_dated_readings())
    distance_section = _distance_section(timeline, period)
    distance = distance_section['distance']
    entries = _cost_entries(vehicle)

    fuels = []
    if vehicle.uses_fuel():
        fuels = [_fuel_section(vehicle, user, fuel_type, period, distance)
                 for fuel_type in vehicle.get_propulsion_fuel_types()]

    years = list(range(today.year, first_day.year - 1, -1))
    return {
        'period': period,
        'years': years,
        'fuels': fuels,
        'costs': _cost_section(vehicle, period, distance, entries),
        'distance': distance_section,
        'yearly': _years(vehicle, user, timeline, entries, first_day, today),
    }
