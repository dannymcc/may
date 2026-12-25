from datetime import datetime
from flask import Blueprint, abort, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from sqlalchemy import func
from flask_babel import gettext as _
from app import db
from app.utils import parse_decimal
from app.models import FuelLog, FuelStation, FuelPriceHistory
from app.services.uk_fuel_prices import UKFuelPriceService

bp = Blueprint('stations', __name__, url_prefix='/stations')


def _manage_station(station_id):
    """Load a station the current account may change: its owner, or an admin.

    Stations are listed for every account, so a route that acts on one by id has
    to check ownership itself. Without this check any signed-in editor could
    rename, favourite, delete or re-price another user's stations.
    """
    station = db.get_or_404(FuelStation, station_id)
    if station.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    return station


@bp.route('/')
@login_required
def index():
    """List all fuel stations (system-wide, visible to all users)"""
    stations = FuelStation.query.order_by(
        FuelStation.is_favorite.desc(),
        FuelStation.times_used.desc()
    ).all()

    return render_template(
        'stations/index.html',
        stations=stations,
        uk_fuel_enabled=UKFuelPriceService.is_enabled(),
    )


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    """Add a new fuel station"""
    if request.method == 'POST':
        station = FuelStation(
            user_id=current_user.id,
            name=request.form.get('name'),
            brand=request.form.get('brand'),
            address=request.form.get('address'),
            city=request.form.get('city'),
            postcode=request.form.get('postcode'),
            notes=request.form.get('notes'),
            is_favorite=request.form.get('is_favorite') == 'on',
        )

        # Optional coordinates
        if request.form.get('latitude'):
            station.latitude = parse_decimal(request.form.get('latitude'))
        if request.form.get('longitude'):
            station.longitude = parse_decimal(request.form.get('longitude'))

        db.session.add(station)
        db.session.commit()

        flash(_('Station "%(name)s" added') % {'name': station.name}, 'success')
        return redirect(url_for('stations.index'))

    return render_template('stations/form.html', station=None)


@bp.route('/<int:station_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(station_id):
    """Edit a fuel station"""
    station = _manage_station(station_id)

    if request.method == 'POST':
        station.name = request.form.get('name')
        station.brand = request.form.get('brand')
        station.address = request.form.get('address')
        station.city = request.form.get('city')
        station.postcode = request.form.get('postcode')
        station.notes = request.form.get('notes')
        station.is_favorite = request.form.get('is_favorite') == 'on'

        if request.form.get('latitude'):
            station.latitude = parse_decimal(request.form.get('latitude'))
        else:
            station.latitude = None
        if request.form.get('longitude'):
            station.longitude = parse_decimal(request.form.get('longitude'))
        else:
            station.longitude = None

        db.session.commit()
        flash(_('Station updated'), 'success')
        return redirect(url_for('stations.index'))

    return render_template('stations/form.html', station=station)


@bp.route('/<int:station_id>/favorite', methods=['POST'])
@login_required
def toggle_favorite(station_id):
    """Toggle favorite status"""
    station = _manage_station(station_id)

    station.is_favorite = not station.is_favorite
    db.session.commit()

    return jsonify({'success': True, 'is_favorite': station.is_favorite})


@bp.route('/<int:station_id>/delete', methods=['POST'])
@login_required
def delete(station_id):
    """Delete a fuel station"""
    station = _manage_station(station_id)

    name = station.name
    db.session.delete(station)
    db.session.commit()

    flash(_('Station "%(name)s" deleted') % {'name': name}, 'success')
    return redirect(url_for('stations.index'))


@bp.route('/api/list')
@login_required
def api_list():
    """Get list of stations for autocomplete/selection"""
    stations = FuelStation.query.order_by(
        FuelStation.is_favorite.desc(),
        FuelStation.times_used.desc()
    ).all()

    return jsonify([{
        'id': s.id,
        'name': s.name,
        'brand': s.brand,
        'address': s.address,
        'is_favorite': s.is_favorite
    } for s in stations])


@bp.route('/<int:station_id>/prices')
@login_required
def price_history(station_id):
    """View price history for a station"""
    station = db.get_or_404(FuelStation, station_id)

    # Get price history ordered by date
    price_records = FuelPriceHistory.query.filter_by(station_id=station_id).order_by(
        FuelPriceHistory.date.desc()
    ).limit(50).all()

    prices = price_records
    # Station prices are public within the instance; linked fill-up volumes
    # are personal vehicle data. Never traverse another user's log in Jinja.
    visible_ids = [v.id for v in current_user.get_all_vehicles()]
    linked_ids = [p.fuel_log_id for p in price_records if p.fuel_log_id]
    visible_logs = {log.id: log for log in FuelLog.query.filter(
        FuelLog.id.in_(linked_ids), FuelLog.vehicle_id.in_(visible_ids)
    ).all()}
    prices_json = [
        {
            'date': p.date.isoformat() if p.date else None,
            'fuel_type': p.fuel_type,
            'price_per_unit': p.price_per_unit,
        }
        for p in price_records
    ]

    period_from = _parse_iso_date(request.args.get('from'))
    period_to = _parse_iso_date(request.args.get('to'))
    if period_from and period_to and period_from > period_to:
        period_from, period_to = period_to, period_from

    return render_template(
        'stations/prices.html',
        station=station,
        prices=prices,
        visible_logs=visible_logs,
        prices_json=prices_json,
        uk_fuel_enabled=UKFuelPriceService.is_enabled(),
        stats=_station_fill_up_stats(station, period_from, period_to),
        period_from=period_from,
        period_to=period_to,
    )


def _parse_iso_date(value):
    """A yyyy-mm-dd query value as a date, or None if missing or malformed."""
    try:
        return datetime.strptime(value, '%Y-%m-%d').date() if value else None
    except ValueError:
        return None


def _station_fill_up_stats(station, period_from=None, period_to=None):
    """Totals for the signed-in user's fill-ups at a station (#447).

    Stations are shared across the instance, but spending is personal, so
    only fill-ups on vehicles the user can access are counted. A fill-up
    belongs to a station when it was saved with the station selected, which
    links it through the station's price history.
    """
    vehicle_ids = [v.id for v in current_user.get_all_vehicles()]
    query = (FuelLog.query
             .join(FuelPriceHistory, FuelPriceHistory.fuel_log_id == FuelLog.id)
             .filter(FuelPriceHistory.station_id == station.id,
                     FuelLog.vehicle_id.in_(vehicle_ids)))
    if period_from:
        query = query.filter(FuelLog.date >= period_from)
    if period_to:
        query = query.filter(FuelLog.date <= period_to)
    logs = query.distinct().all()

    volume = sum(log.volume or 0 for log in logs)
    spent = sum(log.total_cost or 0 for log in logs)
    by_fuel = {}
    for log in logs:
        # Keep grades in their station price series too (e.g. HVO100).
        group = by_fuel.setdefault(log.price_fuel_type, {'volume': 0, 'spent': 0})
        group['volume'] += log.volume or 0
        group['spent'] += log.total_cost or 0
    groups = [dict(fuel_type=fuel_type, **group,
                   average_price=group['spent'] / group['volume'] if group['volume'] else None)
              for fuel_type, group in sorted(by_fuel.items())]
    return {
        'groups': groups,
        'count': len(logs),
        'volume': volume,
        'spent': spent,
        # What was actually paid per unit, discounts included.
        'average_price': spent / volume if volume else None,
        'first': min((log.date for log in logs), default=None),
        'last': max((log.date for log in logs), default=None),
    }


def _flash_uk_refresh(stats):
    """Summarise a UK fuel price refresh as flash messages"""
    if stats['matched']:
        flash(
            _('Updated %(prices)s live prices from %(matched)s forecourts')
            % {'prices': stats['prices'], 'matched': stats['matched']},
            'success',
        )
    elif not stats.get('source_available', True) and stats['errors']:
        flash(_('Fuel price sources are unavailable. Saved prices have been kept.'), 'warning')
    elif stats['errors']:
        flash(_('Some stations could not be matched because fuel price coverage is incomplete.'), 'warning')
    else:
        flash(
            _('No unique forecourt match found. Check the station postcode, address and brand.'),
            'info',
        )

    if stats['errors']:
        flash(
            _('Some retailer feeds could not be read: %(errors)s')
            % {'errors': ', '.join(stats['errors'][:3])},
            'warning',
        )


@bp.route('/uk-prices/refresh', methods=['POST'])
@login_required
def refresh_uk_prices():
    """Pull live UK forecourt prices for this account's stations, or all for an admin"""
    if not UKFuelPriceService.is_enabled():
        flash(_('UK fuel prices are not enabled. An admin can turn them on in Settings.'), 'error')
        return redirect(url_for('stations.index'))

    # Without a scope the service refreshes every station on the instance, so an
    # editor would re-price other accounts' stations from this button.
    stations = None if current_user.is_admin else FuelStation.query.filter_by(
        user_id=current_user.id).all()
    stats = UKFuelPriceService.refresh_prices(stations)
    _flash_uk_refresh(stats)

    return redirect(url_for('stations.index'))


@bp.route('/<int:station_id>/uk-prices/refresh', methods=['POST'])
@login_required
def refresh_station_uk_prices(station_id):
    """Pull live UK forecourt prices for a single station"""
    station = _manage_station(station_id)

    if not UKFuelPriceService.is_enabled():
        flash(_('UK fuel prices are not enabled. An admin can turn them on in Settings.'), 'error')
        return redirect(url_for('stations.price_history', station_id=station.id))

    stats = UKFuelPriceService.refresh_prices([station])
    _flash_uk_refresh(stats)

    return redirect(url_for('stations.price_history', station_id=station.id))


@bp.route('/prices/<int:price_id>/delete', methods=['POST'])
@login_required
def delete_price(price_id):
    """Delete a single fuel price history entry.

    Lets users clean up stale or orphan rows in the Cheapest Fuel table
    (e.g. entries left behind by test logs or pre-cleanup-logic versions).
    """
    price = db.get_or_404(FuelPriceHistory, price_id)

    if price.user_id != current_user.id:
        flash(_('You can only delete your own price entries'), 'error')
        return redirect(url_for('stations.price_history', station_id=price.station_id))

    station_id = price.station_id
    db.session.delete(price)
    db.session.commit()

    flash(_('Price entry deleted'), 'success')
    return redirect(url_for('stations.price_history', station_id=station_id))


@bp.route('/cheapest')
@login_required
def cheapest():
    """Show cheapest stations based on most recent prices"""
    # Get most recent price for each station
    subquery = db.session.query(
        FuelPriceHistory.station_id,
        func.max(FuelPriceHistory.date).label('max_date')
    ).group_by(FuelPriceHistory.station_id).subquery()

    latest_prices = db.session.query(FuelPriceHistory).join(
        subquery,
        db.and_(
            FuelPriceHistory.station_id == subquery.c.station_id,
            FuelPriceHistory.date == subquery.c.max_date
        )
    ).order_by(FuelPriceHistory.price_per_unit.asc()).all()

    # Group by fuel type
    prices_by_type = {}
    for price in latest_prices:
        fuel_type = price.fuel_type
        if fuel_type not in prices_by_type:
            prices_by_type[fuel_type] = []
        prices_by_type[fuel_type].append(price)

    return render_template('stations/cheapest.html', prices_by_type=prices_by_type)
