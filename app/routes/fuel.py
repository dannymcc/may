from app.services.garage_access import selected_vehicles
import os
import uuid
from urllib.parse import urlsplit, parse_qs
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from app import db
from app.utils import (
    parse_decimal, fuel_price_per_unit, fuel_total_cost, clean_currency_code, parse_exchange_rate,
    convert_currency, MAX_EXCHANGE_RATE,
)
from app.models import (
    Vehicle, FuelLog, Attachment, FuelStation, FuelPriceHistory, FUEL_TYPES, FUEL_GRADES_BY_FUEL,
    CURRENCY_SYMBOLS, clean_fuel_grade, NO_FUEL_TYPE,
)
from app.security import (
    validate_file_upload, secure_filename_with_uuid, validate_positive_number,
    get_safe_redirect_url
)
from flask_babel import gettext as _
from app.services.tessie import TessieService

# Sanity ceilings for money fields. They only exist to catch a slipped decimal
# point, so they have to clear the currencies where a litre costs thousands:
# roughly 1,300 CLP, 2,000 ARS, 14,000 IDR or 25,000 VND (#393, #396).
MAX_PRICE_PER_UNIT = 1_000_000
MAX_TOTAL_COST = 100_000_000

bp = Blueprint('fuel', __name__, url_prefix='/fuel')


def fuel_vehicles(vehicles):
    """The vehicles a fill-up can be logged against: not a no-fuel one (#398)."""
    return [v for v in vehicles if not v.is_unpowered()]


def no_fuel_message(vehicle):
    """Why a fill-up was refused for a vehicle with no fuel (#398)."""
    return _('%(name)s has no fuel, so fuel cannot be logged for it.', name=vehicle.name)


def _posted_fuel_type():
    """The fill-up's fuel from the form. "No fuel" describes a vehicle,
    never what went into a tank (#398), so it counts as none given."""
    value = request.form.get('fuel_type') or None
    return None if value == NO_FUEL_TYPE else value


def _no_fuel_vehicles_redirect(writable):
    """Where to send someone with no vehicle a fill-up can go against."""
    if not writable:
        flash(_('Please add a vehicle first'), 'info')
        return redirect(url_for('vehicles.new'))
    flash(_('None of your vehicles takes fuel.'), 'info')
    return redirect(url_for('vehicles.index'))

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf'}


def allowed_file(filename):
    """Legacy function - use validate_file_upload for new code"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


# Amounts the full form takes in another currency (#417): the field each one
# converts into, its ceiling in the currency paid, and the decimal places the
# converted amount keeps (unit prices carry three, money two).
FOREIGN_AMOUNT_FIELDS = (
    ('price_per_unit', MAX_PRICE_PER_UNIT, 3),
    ('discount_per_unit', MAX_PRICE_PER_UNIT, 3),
    ('discount_amount', MAX_TOTAL_COST, 2),
    ('total_cost', MAX_TOTAL_COST, 2),
    ('sales_tax', MAX_TOTAL_COST, 2),
)


def converted_fuel_form():
    """The submitted fuel form with any foreign-currency amounts converted (#417).

    Returns ``(form, conversion, error)``. ``form`` is a mutable copy of the
    request form in which each ``foreign_<field>`` amount that was given
    replaces ``<field>``, converted into the user's own currency; a field left
    blank in the other currency keeps whatever the main form holds.
    ``conversion`` is None when nothing was converted (no rate, or the code is
    the user's own currency), else a dict of the code, the rate and the total
    in the currency paid (None if not given). ``error`` is a message to flash.
    """
    form = request.form.copy()
    try:
        rate = parse_exchange_rate(form.get('exchange_rate'))
    except (ValueError, TypeError):
        return form, None, _('The exchange rate must be a number above 0 and no more than %(max)s.',
                             max=f'{MAX_EXCHANGE_RATE:,}')
    if rate is None:
        # Without a rate there is nothing to convert with
        return form, None, None
    try:
        code = clean_currency_code(form.get('original_currency'))
    except ValueError:
        return form, None, _('A currency code must be three letters, such as EUR.')
    if code is None:
        return form, None, _('Enter the three-letter code of the currency you paid in, such as EUR.')
    if code == (current_user.currency or '').strip().upper():
        # Paid in the user's own currency: nothing to convert
        return form, None, None

    original_total = None
    for field, maximum, places in FOREIGN_AMOUNT_FIELDS:
        raw = form.get('foreign_' + field)
        if raw is None or not str(raw).strip():
            continue
        amount, err = validate_positive_number(raw, field, max_value=maximum)
        if err:
            return form, None, _('Amounts paid in %(currency)s must be numbers of zero or more.',
                                 currency=code)
        converted = convert_currency(amount, rate, places)
        if converted > maximum:
            msg = _('Converted at that rate, an amount comes to more than %(max)s %(currency)s. Check the exchange rate.',
                    max=f'{maximum:,}', currency=current_user.currency)
            return form, None, msg
        if field == 'total_cost':
            original_total = round(amount, 2)
        form[field] = f'{converted:.{places}f}'
    return form, {'currency': code, 'rate': rate, 'total': original_total}, None


def apply_currency_conversion(log, conversion):
    """Record on ``log`` what it was paid in, or clear it when not converted (#417)."""
    if not conversion:
        log.original_currency = log.exchange_rate = log.original_total_cost = None
        return
    log.original_currency = conversion['currency']
    log.exchange_rate = conversion['rate']
    total = conversion['total']
    if total is None and log.total_cost is not None:
        # The total was worked out from the converted price, so take it back
        total = round(log.total_cost / conversion['rate'], 2)
    log.original_total_cost = total


def _currency_codes():
    """Common currency codes to suggest, other than the user's own (#417)."""
    own = (current_user.currency or '').upper()
    return [code for code in sorted(CURRENCY_SYMBOLS) if code != own]


def _parse_iso_date(value):
    """A yyyy-mm-dd query value as a date, or None if missing or malformed."""
    try:
        return datetime.strptime(value, '%Y-%m-%d').date() if value else None
    except ValueError:
        return None


def fuel_return_url():
    """Carry list context through an edit, accepting only the local fuel list."""
    target = request.form.get('next') if request.method == 'POST' else request.args.get('next')
    if not target:
        return None
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    if parts.scheme or parts.netloc or parts.path != url_for('fuel.index'):
        return None
    query = parse_qs(parts.query)
    values = {key: query[key][0] for key in ('vehicle', 'from', 'to') if key in query}
    # A stable row anchor also works when JavaScript/storage is unavailable.
    anchor = parts.fragment
    if not (anchor.startswith(('fuel-log-', 'charging-session-')) and anchor.rsplit('-', 1)[-1].isdigit()):
        anchor = None
    return url_for('fuel.index', **values, _anchor=anchor)


@bp.route('/')
@login_required
def index():
    vehicles = selected_vehicles(current_user)
    vehicle_ids = [v.id for v in vehicles]

    # Optional filters (#452): one vehicle and/or a date range. A vehicle the
    # user cannot see is ignored rather than revealing anything about it.
    vehicle_filter = request.args.get('vehicle', type=int)
    if vehicle_filter not in vehicle_ids:
        vehicle_filter = None
    period_from = _parse_iso_date(request.args.get('from'))
    period_to = _parse_iso_date(request.args.get('to'))
    if period_from and period_to and period_from > period_to:
        period_from, period_to = period_to, period_from
    shown_ids = [vehicle_filter] if vehicle_filter else vehicle_ids
    filtered = bool(vehicle_filter or period_from or period_to)

    def _in_period(query, column):
        if period_from:
            query = query.filter(column >= period_from)
        if period_to:
            query = query.filter(column <= period_to)
        return query

    # Get all fuel logs for user's vehicles
    logs = _in_period(FuelLog.query.filter(
        FuelLog.vehicle_id.in_(shown_ids)
    ), FuelLog.date).order_by(FuelLog.date.desc(), FuelLog.odometer.desc()).all()

    # #175 — also surface charging sessions on this page when the user has EVs.
    # Same-day sessions are ordered by odometer, as on the charging page (#457).
    from app.models import ChargingSession
    charging_sessions = _in_period(ChargingSession.query.filter(
        ChargingSession.vehicle_id.in_(shown_ids)
    ), ChargingSession.date).order_by(
        ChargingSession.date.desc(), ChargingSession.odometer.desc()
    ).all() if shown_ids else []

    # Totals for what is listed (#452)
    totals = {
        'count': len(logs),
        'volume': sum(log.volume or 0 for log in logs),
        'cost': sum(log.total_cost or 0 for log in logs),
    }

    # Sales tax paid per calendar year (#225): businesses reclaim it annually,
    # so the yearly total is what the page needs to show. Only years with tax
    # recorded appear, newest first, and the block is hidden entirely for users
    # who never log it.
    sales_tax_by_year = {}
    for log in logs:
        if log.sales_tax and log.date:
            year = log.date.year
            sales_tax_by_year[year] = sales_tax_by_year.get(year, 0) + log.sales_tax
    sales_tax_by_year = [(year, round(total, 2))
                         for year, total in sorted(sales_tax_by_year.items(), reverse=True)]

    # A no-fuel vehicle is only worth filtering by if it has fill-ups from
    # before it was switched to no fuel (#398).
    filter_vehicles = [v for v in vehicles
                       if not v.is_unpowered() or v.id == vehicle_filter or v.fuel_logs.first()]

    return render_template('fuel/index.html',
                           logs=logs,
                           vehicles=filter_vehicles,
                           vehicle_filter=vehicle_filter,
                           period_from=period_from,
                           period_to=period_to,
                           filtered=filtered,
                           totals=totals,
                           sales_tax_by_year=sales_tax_by_year,
                           charging_sessions=charging_sessions)


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    # A trailer or caravan with no fuel takes no fill-ups (#398).
    writable = current_user.get_writable_vehicles()
    vehicles = fuel_vehicles(writable)

    if not vehicles:
        return _no_fuel_vehicles_redirect(writable)

    if request.method == 'POST':
        vehicle_id = int(request.form.get('vehicle_id'))
        vehicle = db.get_or_404(Vehicle, vehicle_id)

        # Only name the vehicle to someone who may write to it anyway.
        if vehicle in writable and vehicle.is_unpowered():
            flash(no_fuel_message(vehicle), 'error')
            return redirect(url_for('vehicles.view', vehicle_id=vehicle.id))

        # Check access
        if vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('fuel.index'))

        # Amounts paid in another currency become the user's own here (#417)
        form, conversion, err = converted_fuel_form()
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        date_str = request.form.get('date')
        date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.now().date()

        # Validate numeric inputs. A failure sends the user back to the form
        # with the flash: there is no `fuel/new.html` template to re-render.
        odometer, err = validate_positive_number(request.form.get('odometer'), 'Odometer', max_value=9999999)
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        volume, err = validate_positive_number(request.form.get('volume'), 'Volume', max_value=10000)
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        price_per_unit, err = validate_positive_number(form.get('price_per_unit'), 'Price per unit', max_value=MAX_PRICE_PER_UNIT)
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        discount_per_unit = None
        if form.get('discount_per_unit'):
            discount_per_unit, err = validate_positive_number(form.get('discount_per_unit'), 'Discount per unit', max_value=MAX_PRICE_PER_UNIT)
            if err:
                flash(err, 'error')
                return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        # Flat discount off the whole fill-up, e.g. a loyalty-card reward (#416)
        discount_amount = None
        if form.get('discount_amount'):
            discount_amount, err = validate_positive_number(form.get('discount_amount'), 'Discount amount', max_value=MAX_TOTAL_COST)
            if err:
                flash(err, 'error')
                return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        total_cost, err = validate_positive_number(form.get('total_cost'), 'Total cost', max_value=MAX_TOTAL_COST)
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        # Sales tax paid on the fill-up, already included in the total cost (#225)
        sales_tax = None
        if form.get('sales_tax'):
            sales_tax, err = validate_positive_number(form.get('sales_tax'), 'Sales tax', max_value=MAX_TOTAL_COST)
            if err:
                flash(err, 'error')
                return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        # Distance run on this fuel — only bi-fuel vehicles need it (#221)
        fuel_distance = None
        if request.form.get('fuel_distance'):
            fuel_distance, err = validate_positive_number(
                request.form.get('fuel_distance'), 'Distance on this fuel', max_value=9999999)
            if err:
                flash(err, 'error')
                return redirect(url_for('fuel.new', vehicle_id=vehicle_id))

        # Derive the unit price from the amount paid when it was omitted.
        # Add the discounts back because total_cost represents the amount paid
        # after the per-unit (#209) and flat (#416) discounts were applied.
        if price_per_unit is None and volume and total_cost is not None:
            price_per_unit = fuel_price_per_unit(volume, total_cost, discount_per_unit, discount_amount)
            price_per_unit, err = validate_positive_number(
                price_per_unit, 'Price per unit', max_value=MAX_PRICE_PER_UNIT
            )
            if err:
                flash(err, 'error')
                return redirect(url_for('fuel.new'))

        log = FuelLog(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            date=date,
            odometer=odometer or 0,
            odometer_confirmed=odometer is not None,
            volume=volume,
            price_per_unit=price_per_unit,
            discount_per_unit=discount_per_unit,
            discount_amount=discount_amount,
            total_cost=total_cost,
            sales_tax=sales_tax,
            fuel_type=_posted_fuel_type(),
            fuel_grade=clean_fuel_grade(request.form.get('fuel_grade'),
                                        _posted_fuel_type(), vehicle.fuel_type),
            fuel_distance=fuel_distance,
            is_full_tank=request.form.get('is_full_tank') == 'on',
            is_missed=request.form.get('is_missed') == 'on',
            station=request.form.get('station'),
            notes=request.form.get('notes')
        )

        # Calculate total cost if not provided, applying any discounts (#209, #416)
        if log.volume and log.price_per_unit and not log.total_cost:
            log.total_cost = fuel_total_cost(log.volume, log.price_per_unit,
                                             log.discount_per_unit, log.discount_amount)
        apply_currency_conversion(log, conversion)

        db.session.add(log)
        db.session.commit()

        # Auto-save fuel price to history if station is selected
        station_id = request.form.get('station_id', type=int)
        if station_id and log.price_per_unit:
            station = db.session.get(FuelStation, station_id)
            if station:
                # Save price history
                price_history = FuelPriceHistory(
                    station_id=station_id,
                    user_id=current_user.id,
                    fuel_log_id=log.id,
                    date=log.date,
                    fuel_type=log.price_fuel_type,
                    price_per_unit=log.price_per_unit
                )
                db.session.add(price_history)
                station.increment_usage()
                db.session.commit()

        # Handle attachment upload
        if 'attachment' in request.files:
            file = request.files['attachment']
            if file and file.filename and allowed_file(file.filename):
                filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
                file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))

                attachment = Attachment(
                    filename=filename,
                    original_filename=file.filename,
                    file_type=file.filename.rsplit('.', 1)[1].lower(),
                    fuel_log_id=log.id
                )
                db.session.add(attachment)
                db.session.commit()

        flash(_('Fuel log added successfully'), 'success')

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

        return redirect(url_for('fuel.index'))

    # Pre-select vehicle: explicit param > default vehicle preference
    selected_vehicle_id = request.args.get('vehicle_id', type=int) or current_user.default_vehicle_id

    # Get all fuel stations for dropdown (stations are system-wide)
    stations = FuelStation.query.order_by(
        FuelStation.is_favorite.desc(),
        FuelStation.times_used.desc()
    ).all()

    return render_template('fuel/form.html',
                           log=None,
                           vehicles=vehicles,
                           stations=stations,
                           fuel_types=FUEL_TYPES, fuel_grades_by_fuel=FUEL_GRADES_BY_FUEL,
                           currency_codes=_currency_codes(),
                           selected_vehicle_id=selected_vehicle_id)


@bp.route('/<int:log_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(log_id):
    log = db.get_or_404(FuelLog, log_id)
    vehicles = current_user.get_writable_vehicles()
    next_url = fuel_return_url()

    # Check access
    if log.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('fuel.index'))

    if request.method == 'POST':
        # Amounts paid in another currency become the user's own here (#417)
        form, conversion, err = converted_fuel_form()
        if err:
            flash(err, 'error')
            return redirect(url_for('fuel.edit', log_id=log.id, next=next_url))

        # Validate a derived price before mutating the log or its station history.
        derived_price = None
        # An explicit blank still means clear the price (and its history).
        if 'price_per_unit' not in form:
            values = {}
            for field, label, maximum in (
                ('volume', 'Volume', 10000),
                ('total_cost', 'Total cost', MAX_TOTAL_COST),
                ('discount_per_unit', 'Discount per unit', MAX_PRICE_PER_UNIT),
                ('discount_amount', 'Discount amount', MAX_TOTAL_COST),
            ):
                values[field], err = validate_positive_number(
                    form.get(field), label, max_value=maximum)
                if err:
                    flash(err, 'error')
                    return redirect(url_for('fuel.edit', log_id=log.id, next=next_url))
            if values['volume'] and values['total_cost'] is not None:
                derived_price, err = validate_positive_number(
                    fuel_price_per_unit(values['volume'], values['total_cost'],
                                        values['discount_per_unit'], values['discount_amount']),
                    'Price per unit', max_value=MAX_PRICE_PER_UNIT)
                if err:
                    flash(err, 'error')
                    return redirect(url_for('fuel.edit', log_id=log.id, next=next_url))

        # Capture old values before updating for price history sync
        old_price = log.price_per_unit
        old_date = log.date

        new_vehicle_id = request.form.get('vehicle_id', type=int)
        if new_vehicle_id:
            new_vehicle = db.get_or_404(Vehicle, new_vehicle_id)
            # A fill-up can stay on a vehicle later switched to no fuel, but
            # cannot be moved onto one (#398).
            if new_vehicle in vehicles and new_vehicle.is_unpowered() and new_vehicle_id != log.vehicle_id:
                db.session.rollback()
                flash(no_fuel_message(new_vehicle), 'error')
                return redirect(url_for('fuel.edit', log_id=log.id, next=next_url))
            if new_vehicle in vehicles:
                log.vehicle_id = new_vehicle_id
        date_str = request.form.get('date')
        log.date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else log.date
        reading, err = validate_positive_number(request.form.get('odometer'), 'Odometer', max_value=9999999)
        if err:
            db.session.rollback()
            flash(err, 'error')
            return redirect(url_for('fuel.edit', log_id=log.id, next=next_url))
        log.odometer = reading or 0
        log.odometer_confirmed = reading is not None
        log.volume = parse_decimal(request.form.get('volume')) if request.form.get('volume') else None
        log.price_per_unit = parse_decimal(form.get('price_per_unit')) if form.get('price_per_unit') else derived_price
        log.discount_per_unit = parse_decimal(form.get('discount_per_unit')) if form.get('discount_per_unit') else None
        log.discount_amount = parse_decimal(form.get('discount_amount')) if form.get('discount_amount') else None
        log.total_cost = parse_decimal(form.get('total_cost')) if form.get('total_cost') else None
        log.sales_tax = parse_decimal(form.get('sales_tax')) if form.get('sales_tax') else None
        log.fuel_type = _posted_fuel_type()
        log.fuel_grade = clean_fuel_grade(request.form.get('fuel_grade'),
                                          log.fuel_type, log.vehicle.fuel_type)
        log.fuel_distance = parse_decimal(request.form.get('fuel_distance')) if request.form.get('fuel_distance') else None
        log.is_full_tank = request.form.get('is_full_tank') == 'on'
        log.is_missed = request.form.get('is_missed') == 'on'
        log.station = request.form.get('station')
        log.notes = request.form.get('notes')

        # Calculate total cost if not provided, applying any discounts (#209, #416)
        if log.volume and log.price_per_unit and not log.total_cost:
            log.total_cost = fuel_total_cost(log.volume, log.price_per_unit,
                                             log.discount_per_unit, log.discount_amount)
        apply_currency_conversion(log, conversion)

        # Reconcile fuel price history with the edited log.
        # Issue #170: linking a station to an existing log via edit must
        # both create the price-history row (so it shows in "cheapest fuel")
        # and bump the station's `times_used` counter.
        station_id = request.form.get('station_id', type=int)
        # Prefer the exact FK link (#254); fall back to the legacy heuristic
        # only for rows created before fuel_log_id existed. Restricting the
        # heuristic to unlinked rows stops it from grabbing a different log's
        # entry that happens to share the same date and price.
        existing_entry = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).first()
        if not existing_entry and old_price and old_date:
            existing_entry = FuelPriceHistory.query.filter_by(
                user_id=current_user.id,
                date=old_date,
                price_per_unit=old_price,
                fuel_log_id=None,
            ).first()
            if existing_entry:
                # Adopt the legacy row so future edits match exactly.
                existing_entry.fuel_log_id = log.id

        if existing_entry:
            if not log.price_per_unit:
                db.session.delete(existing_entry)
            else:
                existing_entry.price_per_unit = log.price_per_unit
                existing_entry.date = log.date
                # Keep the charted fuel type in step with the log (#268):
                # changing a fill-up from petrol to diesel has to move the
                # price row onto the diesel series too.
                existing_entry.fuel_type = log.price_fuel_type
                if station_id and existing_entry.station_id != station_id:
                    new_station = db.session.get(FuelStation, station_id)
                    if new_station:
                        # Reassigning the log moves the usage count too (#252):
                        # decrement the station we're leaving before bumping the
                        # new one, so no station is over-counted.
                        old_station = existing_entry.station
                        if old_station and old_station.times_used:
                            old_station.times_used = max(0, old_station.times_used - 1)
                        existing_entry.station_id = station_id
                        new_station.increment_usage()
        elif station_id and log.price_per_unit:
            new_station = db.session.get(FuelStation, station_id)
            if new_station:
                db.session.add(FuelPriceHistory(
                    station_id=station_id,
                    user_id=current_user.id,
                    fuel_log_id=log.id,
                    date=log.date,
                    fuel_type=log.price_fuel_type,
                    price_per_unit=log.price_per_unit,
                ))
                new_station.increment_usage()

        # Handle attachment upload
        if 'attachment' in request.files:
            file = request.files['attachment']
            if file and file.filename and allowed_file(file.filename):
                filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
                file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))

                attachment = Attachment(
                    filename=filename,
                    original_filename=file.filename,
                    file_type=file.filename.rsplit('.', 1)[1].lower(),
                    fuel_log_id=log.id
                )
                db.session.add(attachment)

        db.session.commit()
        flash(_('Fuel log updated successfully'), 'success')

        if next_url:
            return redirect(next_url)

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=log.vehicle_id))

        return redirect(url_for('fuel.index'))

    # Get all fuel stations for dropdown (stations are system-wide)
    stations = FuelStation.query.order_by(
        FuelStation.is_favorite.desc(),
        FuelStation.times_used.desc()
    ).all()

    return render_template('fuel/form.html',
                           next_url=next_url,
                           log=log,
                           vehicles=[v for v in vehicles if not v.is_unpowered() or v.id == log.vehicle_id],
                           stations=stations,
                           fuel_types=FUEL_TYPES, fuel_grades_by_fuel=FUEL_GRADES_BY_FUEL,
                           currency_codes=_currency_codes(),
                           selected_vehicle_id=log.vehicle_id)


@bp.route('/<int:log_id>/delete', methods=['POST'])
@login_required
def delete(log_id):
    log = db.get_or_404(FuelLog, log_id)
    vehicles = current_user.get_all_vehicles()

    # Check access
    if log.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('fuel.index'))

    vehicle_id = log.vehicle_id

    # Delete attachments
    for attachment in log.attachments.all():
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.filename)
        if os.path.exists(file_path):
            os.remove(file_path)

    # Clean up matching fuel price history entries and keep each affected
    # station's usage counter in step with the chart view (#252): deleting a
    # log must decrement the overview "used N times" counter, not just drop the
    # price-history row the chart reads from.
    # Prefer the exact FK link (#254); the legacy heuristic only considers
    # unlinked rows so it can never delete another log's price entry.
    entries = FuelPriceHistory.query.filter_by(fuel_log_id=log.id).all()
    if not entries and log.price_per_unit and log.date:
        entries = FuelPriceHistory.query.filter(
            FuelPriceHistory.user_id == current_user.id,
            FuelPriceHistory.date == log.date,
            FuelPriceHistory.price_per_unit == log.price_per_unit,
            FuelPriceHistory.fuel_log_id.is_(None)
        ).all()
    if entries:
        for entry in entries:
            station = entry.station
            if station and station.times_used:
                station.times_used = max(0, station.times_used - 1)
            db.session.delete(entry)

    db.session.delete(log)
    db.session.commit()
    flash(_('Fuel log deleted successfully'), 'success')
    # Redirect back to vehicle page if we came from there (#283), using the
    # same `return_to` token the new and edit routes take (#312).
    return_to = request.form.get('return_to') or request.args.get('return_to')
    if return_to == 'vehicle':
        return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

    # Return to wherever the delete came from (#298): deleting from the fuel
    # log should stay there rather than bouncing to the vehicle page. `next`
    # stays supported so existing links and bookmarks keep working.
    next_url = get_safe_redirect_url(request.form.get('next'), default=None)
    return redirect(next_url or url_for('vehicles.view', vehicle_id=vehicle_id))


@bp.route('/<int:log_id>/attachments/<int:attachment_id>/delete', methods=['POST'])
@login_required
def delete_attachment(log_id, attachment_id):
    log = db.get_or_404(FuelLog, log_id)
    vehicles = current_user.get_all_vehicles()

    if log.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('fuel.index'))

    attachment = db.get_or_404(Attachment, attachment_id)
    if attachment.fuel_log_id != log_id:
        flash(_('Access denied'), 'error')
        return redirect(url_for('fuel.edit', log_id=log_id))

    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.filename)
    if os.path.exists(file_path):
        os.remove(file_path)

    db.session.delete(attachment)
    db.session.commit()
    flash(_('Attachment deleted'), 'success')
    return redirect(url_for('fuel.edit', log_id=log_id))


def get_last_fuel_price(vehicle, user_id):
    """Get the most recent fuel price for a vehicle, or None."""
    last_log = FuelLog.query.filter(
        FuelLog.vehicle_id == vehicle.id,
        FuelLog.user_id == user_id,
        FuelLog.effective_fuel_type_filter(vehicle.get_primary_fuel_type(), vehicle.fuel_type),
        FuelLog.price_per_unit >= 0,
        FuelLog.price_per_unit <= MAX_PRICE_PER_UNIT
    ).order_by(FuelLog.date.desc(), FuelLog.id.desc()).first()
    return last_log.price_per_unit if last_log else None


@bp.route('/quick', methods=['GET', 'POST'])
@login_required
def quick():
    """Quick entry mode - simplified single-screen fuel entry for mobile"""
    from app.models import FuelStation

    # A trailer or caravan with no fuel takes no fill-ups (#398).
    writable = current_user.get_writable_vehicles()
    vehicles = fuel_vehicles(writable)

    if not vehicles:
        return _no_fuel_vehicles_redirect(writable)

    # Get all fuel stations for dropdown (stations are system-wide)
    stations = FuelStation.query.order_by(
        FuelStation.is_favorite.desc(),
        FuelStation.times_used.desc()
    ).all()

    if request.method == 'POST':
        vehicle_id = int(request.form.get('vehicle_id'))
        vehicle = db.get_or_404(Vehicle, vehicle_id)

        if vehicle in writable and vehicle.is_unpowered():
            flash(no_fuel_message(vehicle), 'error')
            return redirect(url_for('fuel.quick'))

        if vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('fuel.quick'))

        volume = parse_decimal(request.form.get('volume')) if request.form.get('volume') else None
        total_cost = parse_decimal(request.form.get('total_cost')) if request.form.get('total_cost') else None
        price_per_unit = parse_decimal(request.form.get('price_per_unit')) if request.form.get('price_per_unit') else None

        # Derive missing value if two of the three are provided
        if volume and price_per_unit is not None and total_cost is None:
            total_cost = round(volume * price_per_unit, 2)
        elif volume and total_cost is not None and price_per_unit is None:
            price_per_unit = round(total_cost / volume, 3)

        log = FuelLog(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            date=datetime.now().date(),
            odometer=parse_decimal(request.form.get('odometer')),
            volume=volume,
            total_cost=total_cost,
            price_per_unit=price_per_unit,
            fuel_type=_posted_fuel_type(),
            fuel_grade=clean_fuel_grade(request.form.get('fuel_grade'),
                                        _posted_fuel_type(), vehicle.fuel_type),
            is_full_tank=request.form.get('is_full_tank') == 'on',
            station=request.form.get('station'),
        )

        db.session.add(log)
        db.session.commit()

        # Associate with a saved station the same way fuel.new() does (#252):
        # record a FuelPriceHistory row and bump the usage counter together, so
        # quick logs show up in the station chart view and keep the overview
        # counter in step. Prefer the station_id sent by the dropdown; fall back
        # to a name match for manually typed stations.
        station_id = request.form.get('station_id', type=int)
        station = None
        if station_id:
            station = db.session.get(FuelStation, station_id)
        else:
            station_name = request.form.get('station')
            if station_name:
                station = FuelStation.query.filter_by(
                    user_id=current_user.id,
                    name=station_name
                ).first()
        if station and log.price_per_unit is not None:
            db.session.add(FuelPriceHistory(
                station_id=station.id,
                user_id=current_user.id,
                fuel_log_id=log.id,
                date=log.date,
                fuel_type=log.price_fuel_type,
                price_per_unit=log.price_per_unit,
            ))
            station.increment_usage()
            db.session.commit()

        flash(_('Fuel log added!'), 'success')

        # Return to quick entry or vehicle page based on preference
        if request.form.get('add_another'):
            return redirect(url_for('fuel.quick', vehicle_id=vehicle_id))
        return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

    # Pre-select vehicle: explicit param > default vehicle preference > single vehicle
    selected_vehicle_id = request.args.get('vehicle_id', type=int)
    if not selected_vehicle_id and current_user.default_vehicle_id in [v.id for v in vehicles]:
        selected_vehicle_id = current_user.default_vehicle_id
    if not selected_vehicle_id and len(vehicles) == 1:
        selected_vehicle_id = vehicles[0].id

    # Resolve defaults only from vehicles this user can access.
    vehicle = next((v for v in vehicles if v.id == selected_vehicle_id), vehicles[0])
    if selected_vehicle_id != vehicle.id:
        selected_vehicle_id = None
    last_odometer = vehicle.get_last_odometer()
    last_prices = {v.id: get_last_fuel_price(v, current_user.id) for v in vehicles}
    last_price = last_prices[vehicle.id]

    return render_template('fuel/quick.html',
                           vehicles=vehicles,
                           stations=stations,
                           selected_vehicle_id=selected_vehicle_id,
                           last_odometer=last_odometer,
                           last_price=last_price,
                           last_prices=last_prices)
