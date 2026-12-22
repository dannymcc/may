import math

from app.services.garage_access import selected_vehicles
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from flask_babel import gettext as _
from app import db
from app.utils import parse_decimal
from app.routes.fuel import fuel_return_url
from app.models import Vehicle, ChargingSession, CHARGER_TYPES

def _soc_input(field):
    """Read a state-of-charge percentage, rounded to the whole percent stored.

    Cars and chargers report figures such as 74.5%. The field used to demand a
    whole number, and on mobile browsers that give no validation message the
    form simply refused to submit (#390). A value that is not a number at all,
    or falls outside 0-100, is left blank rather than failing the whole entry.
    """
    raw = request.form.get(field)
    if not raw:
        return None
    try:
        value = parse_decimal(raw)
    except (TypeError, ValueError):
        return None
    if value is None or not 0 <= value <= 100:
        return None
    return int(round(value))


def _known_networks(vehicle_ids):
    """Distinct charging networks already used on these vehicles (#420).

    Scoped like the expense form's vendor suggestions: only sessions on
    vehicles the user may log against, so nothing leaks between accounts.
    """
    if not vehicle_ids:
        return []
    rows = db.session.query(ChargingSession.network).filter(
        ChargingSession.vehicle_id.in_(vehicle_ids),
        ChargingSession.network.isnot(None),
        ChargingSession.network != '',
    ).distinct().order_by(ChargingSession.network).all()
    return [r[0] for r in rows]


def _location_defaults(vehicle_ids):
    """Previously used charging locations and what to prefill for each (#382).

    Returns ``(locations, defaults)``: the distinct location names, sorted,
    for the form's suggestions, and per location (keyed case-insensitively)
    the network, charger type and price per kWh from the most recent
    session there that recorded each. The form copies those only into
    fields that are still empty. Scoped like :func:`_known_networks`.
    """
    if not vehicle_ids:
        return [], {}
    rows = db.session.query(
        ChargingSession.location, ChargingSession.network,
        ChargingSession.charger_type, ChargingSession.cost_per_kwh,
    ).filter(
        ChargingSession.vehicle_id.in_(vehicle_ids),
        ChargingSession.location.isnot(None),
        ChargingSession.location != '',
    ).order_by(ChargingSession.date.desc(), ChargingSession.start_time.desc(),
               ChargingSession.id.desc()).all()
    charger_type_values = {value for value, _label in CHARGER_TYPES}
    names = {}
    defaults = {}
    for location, network, charger_type, cost_per_kwh in rows:
        name = location.strip()
        if not name:
            continue
        key = name.lower()
        names.setdefault(key, name)
        entry = defaults.setdefault(key, {})
        if network and 'network' not in entry:
            entry['network'] = network
        if charger_type in charger_type_values and 'charger_type' not in entry:
            entry['charger_type'] = charger_type
        if (cost_per_kwh is not None and math.isfinite(cost_per_kwh) and cost_per_kwh >= 0
                and 'cost_per_kwh' not in entry):
            entry['cost_per_kwh'] = cost_per_kwh
    return sorted(names.values(), key=str.lower), defaults


def _form_suggestions(vehicles):
    """Template context for the charging form's autocomplete fields."""
    vehicle_ids = [v.id for v in vehicles]
    known_locations, location_defaults = _location_defaults(vehicle_ids)
    return {
        'known_networks': _known_networks(vehicle_ids),
        'known_locations': known_locations,
        'location_defaults': location_defaults,
    }


bp = Blueprint('charging', __name__, url_prefix='/charging')


def _set_end_date(session):
    raw = request.form.get('end_date')
    session.end_date = datetime.strptime(raw, '%Y-%m-%d').date() if raw else None
    session.validate_timing()


@bp.route('/')
@login_required
def index():
    """List all charging sessions"""
    vehicles = selected_vehicles(current_user)
    vehicle_ids = [v.id for v in vehicles]

    # Only show vehicles that can charge (EVs, hybrids, plug-in hybrids)
    ev_vehicles = [v for v in vehicles if v.is_electric()]

    # Get filter parameters
    vehicle_filter = request.args.get('vehicle', type=int)

    # Base query
    query = ChargingSession.query.filter(ChargingSession.vehicle_id.in_(vehicle_ids))

    # Apply filters
    if vehicle_filter:
        query = query.filter(ChargingSession.vehicle_id == vehicle_filter)

    sessions = query.order_by(ChargingSession.date.desc(), ChargingSession.odometer.desc()).all()

    # Calculate totals
    total_kwh = sum(s.kwh_added or 0 for s in sessions)
    total_cost = sum(s.total_cost or 0 for s in sessions)

    return render_template('charging/index.html',
                           sessions=sessions,
                           consumption_by_id={key: value for vehicle in vehicles
                                              for key, value in vehicle.get_charging_consumption_by_id().items()},
                           soc_estimates_by_id={key: value for vehicle in vehicles
                                                for key, value in vehicle.get_charging_soc_estimates().items()},
                           vehicles=ev_vehicles,
                           charger_types=CHARGER_TYPES,
                           vehicle_filter=vehicle_filter,
                           total_kwh=total_kwh,
                           total_cost=total_cost)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Create a new charging session"""
    vehicles = current_user.get_writable_vehicles()
    ev_vehicles = [v for v in vehicles if v.is_electric()]

    if not ev_vehicles:
        flash(_('No electric vehicles found. Add an EV or hybrid vehicle first.'), 'info')
        return redirect(url_for('vehicles.new'))

    if request.method == 'POST':
        vehicle_id = int(request.form.get('vehicle_id'))
        vehicle = db.get_or_404(Vehicle, vehicle_id)

        if vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('charging.index'))

        # A trailer or caravan with no fuel plugs into nothing (#398).
        if vehicle.is_unpowered():
            flash(_('%(name)s has no fuel, so charging cannot be logged for it.', name=vehicle.name), 'error')
            return redirect(url_for('vehicles.view', vehicle_id=vehicle.id))

        date_str = request.form.get('date')
        date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.now().date()

        start_time = None
        end_time = None
        if request.form.get('start_time'):
            start_time = datetime.strptime(request.form.get('start_time'), '%H:%M').time()
        if request.form.get('end_time'):
            end_time = datetime.strptime(request.form.get('end_time'), '%H:%M').time()

        session = ChargingSession(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            date=date,
            start_time=start_time,
            end_time=end_time,
            odometer=parse_decimal(request.form.get('odometer')) if request.form.get('odometer') else None,
            kwh_added=parse_decimal(request.form.get('kwh_added')) if request.form.get('kwh_added') else None,
            is_partial=request.form.get('is_partial') == 'on',
            is_missed=request.form.get('is_missed') == 'on',
            start_soc=_soc_input('start_soc'),
            end_soc=_soc_input('end_soc'),
            cost_per_kwh=parse_decimal(request.form.get('cost_per_kwh')) if request.form.get('cost_per_kwh') else None,
            total_cost=parse_decimal(request.form.get('total_cost')) if request.form.get('total_cost') else None,
            charger_type=request.form.get('charger_type'),
            location=request.form.get('location'),
            network=request.form.get('network'),
            notes=request.form.get('notes')
        )

        # Work out the total from the price, or the price from the total (#420)
        try:
            _set_end_date(session)
        except ValueError:
            flash(_('Charging must end on or after it starts.'), 'error')
            return redirect(url_for('charging.new', vehicle_id=vehicle_id))
        session.fill_derived_costs()

        db.session.add(session)
        db.session.commit()

        flash(_('Charging session logged successfully'), 'success')
        return redirect(url_for('charging.index'))

    # Pre-select vehicle if provided
    selected_vehicle_id = request.args.get('vehicle_id', type=int)

    # Duplicating a session starts the form from its vehicle, location,
    # network, charger type and price per kWh (#382). Access is checked as
    # the edit route does: only sessions on vehicles the user can write to.
    duplicate_of = None
    duplicate_id = request.args.get('duplicate', type=int)
    if duplicate_id:
        duplicate_of = db.get_or_404(ChargingSession, duplicate_id)
        if duplicate_of.vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('charging.index'))
        selected_vehicle_id = duplicate_of.vehicle_id

    return render_template('charging/form.html',
                           session=None,
                           duplicate_of=duplicate_of,
                           vehicles=ev_vehicles,
                           charger_types=CHARGER_TYPES,
                           **_form_suggestions(vehicles),
                           selected_vehicle_id=selected_vehicle_id)


@bp.route('/<int:session_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(session_id):
    """Edit an existing charging session"""
    session = db.get_or_404(ChargingSession, session_id)
    next_url = fuel_return_url()
    vehicles = current_user.get_writable_vehicles()
    ev_vehicles = [v for v in vehicles if v.is_electric()]

    if session.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('charging.index'))

    if request.method == 'POST':
        # Move a session logged against the wrong vehicle (#460); only to
        # another vehicle that can charge, as the form offers.
        new_vehicle_id = request.form.get('vehicle_id', type=int)
        if new_vehicle_id and new_vehicle_id != session.vehicle_id:
            new_vehicle = db.session.get(Vehicle, new_vehicle_id)
            if new_vehicle in ev_vehicles:
                session.vehicle_id = new_vehicle_id
                session.vehicle = new_vehicle

        date_str = request.form.get('date')
        session.date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else session.date

        if request.form.get('start_time'):
            session.start_time = datetime.strptime(request.form.get('start_time'), '%H:%M').time()
        else:
            session.start_time = None
        if request.form.get('end_time'):
            session.end_time = datetime.strptime(request.form.get('end_time'), '%H:%M').time()
        else:
            session.end_time = None

        session.odometer = parse_decimal(request.form.get('odometer')) if request.form.get('odometer') else None
        session.kwh_added = parse_decimal(request.form.get('kwh_added')) if request.form.get('kwh_added') else None
        for flag in ('is_partial', 'is_missed'):
            if 'charge_flags_present' in request.form or flag in request.form:
                setattr(session, flag, request.form.get(flag) == 'on')
        session.start_soc = _soc_input('start_soc')
        session.end_soc = _soc_input('end_soc')
        session.cost_per_kwh = parse_decimal(request.form.get('cost_per_kwh')) if request.form.get('cost_per_kwh') else None
        session.total_cost = parse_decimal(request.form.get('total_cost')) if request.form.get('total_cost') else None
        session.charger_type = request.form.get('charger_type')
        session.location = request.form.get('location')
        session.network = request.form.get('network')
        session.notes = request.form.get('notes')

        # Work out the total from the price, or the price from the total (#420)
        try:
            _set_end_date(session)
        except ValueError:
            db.session.rollback()
            flash(_('Charging must end on or after it starts.'), 'error')
            return redirect(url_for('charging.edit', session_id=session_id))
        session.fill_derived_costs()

        db.session.commit()
        flash(_('Charging session updated successfully'), 'success')
        return redirect(next_url or url_for('charging.index'))

    return render_template('charging/form.html',
                           session=session,
                           next_url=next_url,
                           vehicles=ev_vehicles,
                           charger_types=CHARGER_TYPES,
                           **_form_suggestions(vehicles),
                           selected_vehicle_id=session.vehicle_id)


@bp.route('/<int:session_id>/delete', methods=['POST'])
@login_required
def delete(session_id):
    """Delete a charging session"""
    session = db.get_or_404(ChargingSession, session_id)
    vehicles = current_user.get_all_vehicles()

    if session.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('charging.index'))

    db.session.delete(session)
    db.session.commit()
    flash(_('Charging session deleted successfully'), 'success')
    return redirect(url_for('charging.index'))
