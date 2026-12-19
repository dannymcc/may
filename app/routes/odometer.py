import math
from datetime import date
from flask import Blueprint, request, render_template, redirect, url_for, abort, flash
from flask_login import login_required, current_user
from flask_babel import gettext as _
from app import db
from app.models import Vehicle, OdometerReading
from app.services.mileage_history import history
from app.utils import parse_decimal

bp = Blueprint('odometer', __name__, url_prefix='/vehicles')


def _vehicle(vehicle_id):
    vehicle = db.get_or_404(Vehicle, vehicle_id)
    if vehicle not in current_user.get_all_vehicles():
        abort(404)
    return vehicle


@bp.route('/<int:vehicle_id>/mileage', methods=['GET', 'POST'])
@login_required
def index(vehicle_id):
    vehicle = _vehicle(vehicle_id)
    if request.method == 'POST':
        quick = request.form.get('quick')
        destination = (url_for('vehicles.index', archived='true') if quick == 'archived' else
                       url_for('vehicles.index') if quick == 'list' else
                       url_for('vehicles.view', vehicle_id=vehicle.id) if quick == 'vehicle' else
                       url_for('odometer.index', vehicle_id=vehicle.id))
        if quick and vehicle.uses_tessie_odometer():
            abort(400)
        try:
            day = date.today() if quick else date.fromisoformat(request.form.get('date', ''))
            reading = parse_decimal(request.form.get('reading', ''))
            if reading is None or not math.isfinite(reading) or not 0 <= reading <= 99999999 or day > date.today():
                raise ValueError()
        except (ValueError, TypeError):
            flash(_('Enter a valid date and a nonnegative meter reading.'), 'error')
            return redirect(destination)
        db.session.add(OdometerReading(vehicle_id=vehicle.id, user_id=current_user.id,
                        date=day, reading=reading, notes=request.form.get('notes', '').strip()[:2000] or None))
        db.session.commit()
        flash(_('Meter reading saved.'), 'success')
        return redirect(destination)
    bounds = []
    for key in ('from', 'to'):
        try:
            bounds.append(date.fromisoformat(request.args[key]))
        except (ValueError, KeyError):
            bounds.append(None)
    start, end = bounds
    if start and end and start > end:
        start, end = end, start
    return render_template('vehicles/mileage.html', vehicle=vehicle, start=start, end=end,
                           today=date.today(), chart=history(vehicle, start, end),
                           readings=vehicle.odometer_readings.order_by(OdometerReading.date.desc(), OdometerReading.id.desc()).all())


@bp.route('/<int:vehicle_id>/mileage/<int:reading_id>/delete', methods=['POST'])
@login_required
def delete(vehicle_id, reading_id):
    _vehicle(vehicle_id)
    reading = db.get_or_404(OdometerReading, reading_id)
    if reading.vehicle_id != vehicle_id:
        abort(404)
    db.session.delete(reading)
    db.session.commit()
    return redirect(url_for('odometer.index', vehicle_id=vehicle_id))
