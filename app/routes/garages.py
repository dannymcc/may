from urllib.parse import urlsplit
from flask import Blueprint, render_template, request, redirect, url_for, session, abort, flash
from flask_login import login_required, current_user
from flask_babel import gettext as _
from app import db
from app.models import Garage, GarageMember, Vehicle, User

bp = Blueprint('garages', __name__, url_prefix='/garages')


def _manage(garage_id):
    garage = db.get_or_404(Garage, garage_id)
    if not garage.can_manage(current_user):
        abort(403)
    return garage


@bp.route('/', methods=['GET', 'POST'])
@login_required
def index():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name or len(name) > 100:
            flash(_('Enter a garage name of up to 100 characters.'), 'error')
        else:
            garage = Garage(owner_id=current_user.id, name=name)
            db.session.add(garage)
            db.session.commit()
            return redirect(url_for('garages.view', garage_id=garage.id))
    return render_template('garages/index.html', garages=current_user.get_garages())


@bp.route('/select', methods=['POST'])
@login_required
def select():
    value = request.form.get('garage', 'all')
    if value not in ('all', 'ungrouped') and value not in {str(g.id) for g in current_user.get_garages()}:
        abort(403)
    session['garage_selection'] = value
    target = request.form.get('next', '')
    allowed = {'/dashboard', '/vehicles/', '/fuel/', '/expenses/', '/charging/', '/trips/', '/maintenance/', '/reminders/', '/recurring/', '/documents/', '/notes/', '/allowance/', '/tires/'}
    try:
        parsed = urlsplit(target)
        safe = not parsed.scheme and not parsed.netloc and not target.startswith('//') and '\\' not in target and parsed.path in allowed
    except ValueError:
        safe = False
    return redirect(target if safe else url_for('main.dashboard'))


@bp.route('/<int:garage_id>')
@login_required
def view(garage_id):
    garage = db.get_or_404(Garage, garage_id)
    if not garage.can_access(current_user):
        abort(404)
    assignable = [v for v in current_user.get_all_vehicles()
                  if v.garage_id != garage.id and (v.owner_id == current_user.id or current_user.is_admin
                     or (v.garage and v.garage.can_manage(current_user)))
                  and (not v.garage or v.garage.can_manage(current_user))
                  and current_user.can_write_vehicle(v)]
    return render_template('garages/view.html', garage=garage,
                           manage=garage.can_manage(current_user) and current_user.can_write('vehicles'),
                           vehicles=garage.vehicles.order_by(Vehicle.name).all(), assignable=assignable)


@bp.route('/<int:garage_id>/members', methods=['POST'])
@login_required
def member(garage_id):
    garage = _manage(garage_id)
    user = User.query.filter_by(username=request.form.get('username', '').strip()).first()
    role = request.form.get('role')
    if user is None or user.id == garage.owner_id or role not in ('viewer', 'editor', 'remove'):
        abort(400)
    existing = db.session.get(GarageMember, (garage.id, user.id))
    if role == 'remove':
        if existing:
            db.session.delete(existing)
    elif existing:
        existing.role = role
    else:
        db.session.add(GarageMember(garage_id=garage.id, user_id=user.id, role=role))
    db.session.commit()
    return redirect(url_for('garages.view', garage_id=garage.id))


@bp.route('/<int:garage_id>/vehicles', methods=['POST'])
@login_required
def assign(garage_id):
    garage = _manage(garage_id)
    vehicle = db.get_or_404(Vehicle, request.form.get('vehicle_id', type=int))
    if not (vehicle.owner_id == current_user.id or current_user.is_admin
            or (vehicle.garage and vehicle.garage.can_manage(current_user))):
        abort(403)
    if vehicle.garage and not vehicle.garage.can_manage(current_user):
        abort(403)
    vehicle.garage = None if request.form.get('remove') == '1' and vehicle.garage_id == garage.id else garage
    db.session.commit()
    return redirect(url_for('garages.view', garage_id=garage.id))


@bp.route('/<int:garage_id>/rename', methods=['POST'])
@login_required
def rename(garage_id):
    garage = _manage(garage_id)
    name = request.form.get('name', '').strip()
    if not name or len(name) > 100:
        abort(400)
    garage.name = name
    db.session.commit()
    return redirect(url_for('garages.view', garage_id=garage.id))


@bp.route('/<int:garage_id>/owner', methods=['POST'])
@login_required
def transfer(garage_id):
    garage = _manage(garage_id)
    user = User.query.filter_by(username=request.form.get('username', '').strip()).first()
    if user is None or not user.has_full_write_access:
        abort(400)
    # Transfer is an explicit management action. The previous owner retains
    # editor access, and the incoming owner no longer needs a member row.
    old_owner = garage.owner_id
    existing = db.session.get(GarageMember, (garage.id, old_owner))
    if existing is None:
        db.session.add(GarageMember(garage_id=garage.id, user_id=old_owner, role='editor'))
    incoming = db.session.get(GarageMember, (garage.id, user.id))
    if incoming:
        db.session.delete(incoming)
    garage.owner_id = user.id
    db.session.commit()
    return redirect(url_for('garages.view', garage_id=garage.id))


@bp.route('/<int:garage_id>/delete', methods=['POST'])
@login_required
def delete(garage_id):
    garage = _manage(garage_id)
    if garage.vehicles.count():
        flash(_('Move vehicles out before deleting this garage.'), 'error')
        return redirect(url_for('garages.view', garage_id=garage.id))
    db.session.delete(garage)
    db.session.commit()
    return redirect(url_for('garages.index'))
