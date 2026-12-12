"""Dated meter history and explicitly estimated usage between observations."""
from collections import defaultdict
from datetime import date, timedelta
import calendar
import math
from app import db
from app.models import FuelLog, TireMeasurement, Tire, TireSet


def history(vehicle, start=None, end=None):
    points = []
    points += [(r.date, r.odometer) for r in vehicle.fuel_logs.filter(FuelLog.recorded_odometer_filter()).all()]
    points += [(r.date, r.odometer) for r in vehicle.charging_sessions.all()]
    points += [(r.date, r.odometer) for r in vehicle.expenses.all()]
    points += [(r.date, r.reading) for r in vehicle.odometer_readings.all()]
    for trip in vehicle.trips.all():
        points.extend([(trip.date, trip.start_odometer), (trip.date, trip.end_odometer)])
    points += db.session.query(TireMeasurement.measured_date, TireMeasurement.odometer).join(Tire).join(TireSet).filter(TireSet.vehicle_id == vehicle.id).all()
    daily = {}
    for day, reading in points:
        if day and day <= date.today() and reading is not None and math.isfinite(reading) and reading >= 0:
            daily[day] = max(daily.get(day, reading), reading)
    ordered = sorted(daily.items())
    shown = [(day, reading) for day, reading in ordered
             if (not start or day >= start) and (not end or day <= end)]
    result = {'labels': [day.isoformat() for day, _ in shown],
              'readings': [reading for _, reading in shown],
              'decreases': any(b[1] < a[1] for a, b in zip(ordered, ordered[1:]))}
    for period in ('weekly', 'monthly'):
        totals = defaultdict(float)
        for (day_a, a), (day_b, b) in zip(ordered, ordered[1:]):
            if b < a or day_a == day_b:
                continue  # Meter resets/typos cannot yield trustworthy usage.
            cursor = max(day_a, start) if start else day_a
            stop = min(day_b, end + timedelta(days=1)) if end and end < date.max else day_b
            while cursor < stop:
                if period == 'weekly':
                    bucket = cursor - timedelta(days=cursor.weekday())
                    boundary = bucket + timedelta(days=7)
                else:
                    bucket = cursor.replace(day=1)
                    boundary = bucket + timedelta(days=calendar.monthrange(bucket.year, bucket.month)[1])
                until = min(stop, boundary)
                totals[bucket.isoformat()] += (b-a) * (until-cursor).days / (day_b-day_a).days
                cursor = until
        result[period] = {'labels': sorted(totals), 'values': [round(totals[k], 2) for k in sorted(totals)]}
    return result
