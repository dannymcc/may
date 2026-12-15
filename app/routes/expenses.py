from app.services.garage_access import selected_vehicles
import os
import uuid
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from flask_babel import gettext as _
from sqlalchemy import case, func
from app import db
from app.utils import parse_decimal
from app.models import Vehicle, Expense, Attachment, MaintenanceSchedule, Reminder, EXPENSE_CATEGORIES
from app.routes.reminders import complete_reminder
from app.routes.maintenance import mark_performed

bp = Blueprint('expenses', __name__, url_prefix='/expenses')

# The maintenance type of a schedule created from an expense (#478).
MAINTENANCE_TYPE_FOR_CATEGORY = {'service': 'full_service'}

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf'}


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def parse_optional_float(value):
    """Parse an optional numeric form field, treating blank or literal
    'None' strings as an absent value rather than a parse error."""
    if value is None or value.strip() == '' or value.strip() == 'None':
        return None
    return parse_decimal(value)


def _save_attachments(expense, files):
    """Save uploaded receipts against an expense (#234).

    Accepts any number of files, ignores empty file inputs, and returns the
    names of the files skipped because of a disallowed extension so the
    caller can tell the user rather than dropping them silently.
    """
    skipped = []
    for file in files:
        if not file or not file.filename:
            continue
        if not allowed_file(file.filename):
            skipped.append(file.filename)
            continue

        filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
        file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], filename))

        db.session.add(Attachment(
            filename=filename,
            original_filename=file.filename,
            file_type=file.filename.rsplit('.', 1)[1].lower(),
            expense_id=expense.id
        ))
    return skipped


def _flash_skipped_attachments(skipped):
    if skipped:
        flash(_('These files were not saved because the file type is not '
                'supported: %(names)s') % {'names': ', '.join(skipped)}, 'warning')


def _attachments_by_expense(expense_ids):
    """Attachments for the listed expenses, keyed by expense id.

    Expense.attachments is lazy='dynamic', so loading them in the template
    would run one query per row.
    """
    grouped = {}
    if not expense_ids:
        return grouped
    attachments = Attachment.query.filter(
        Attachment.expense_id.in_(expense_ids)
    ).order_by(Attachment.id).all()
    for attachment in attachments:
        grouped.setdefault(attachment.expense_id, []).append(attachment)
    return grouped


def _known_vendors(vehicle_ids):
    """Distinct vendors previously used on the user's expenses (#213)."""
    if not vehicle_ids:
        return []
    rows = db.session.query(Expense.vendor).filter(
        Expense.vehicle_id.in_(vehicle_ids),
        Expense.vendor.isnot(None),
        Expense.vendor != '',
    ).distinct().order_by(Expense.vendor).all()
    return [r[0] for r in rows]


def _active_schedules(vehicle_ids):
    """Active maintenance schedules for the linking dropdown (#86)."""
    if not vehicle_ids:
        return []
    return MaintenanceSchedule.query.filter(
        MaintenanceSchedule.vehicle_id.in_(vehicle_ids),
        MaintenanceSchedule.is_active.is_(True),
    ).order_by(MaintenanceSchedule.name).all()


def _schedule_options(vehicle_ids):
    """Schedules the expense form may offer, or none for an account that
    may not change maintenance (#478)."""
    if not current_user.can_write('maintenance'):
        return []
    return _active_schedules(vehicle_ids)


# Upper bounds for an interval typed on the expense form. Anything larger is
# a typo, and would overflow the date arithmetic (months) or the integer
# column (distance) rather than describe real maintenance.
MAX_INTERVAL_MONTHS = 1200
MAX_INTERVAL_DISTANCE = 10_000_000


def _positive_int(value, maximum):
    """A whole interval from 1 to ``maximum`` from a form field, or None."""
    try:
        number = int(parse_decimal(value)) if value not in (None, '') else None
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number and 0 < number <= maximum else None


def _apply_maintenance(expense, vehicle):
    """Mark linked schedules performed and create a new one (#86, #387, #478).

    Linked schedules must belong to the expense's own vehicle; anything else
    is ignored. Both actions stamp the expense's date and reading (or, with
    no reading, the vehicle's latest) as the last time the work was done.
    Returns the flash messages to show once the expense is saved.
    """
    messages = []
    if not current_user.can_write('maintenance') or not current_user.can_write_vehicle(vehicle):
        return messages

    odometer = expense.odometer if expense.odometer is not None else vehicle.get_last_odometer()

    schedule_ids = request.form.getlist('maintenance_schedule_id', type=int)
    for schedule_id in dict.fromkeys(schedule_ids):
        if not schedule_id:
            continue
        schedule = db.session.get(MaintenanceSchedule, schedule_id)
        if not (schedule and schedule.vehicle_id == vehicle.id and schedule.is_active):
            continue
        if schedule.last_performed_date and expense.date < schedule.last_performed_date:
            # An older expense must not wind the schedule back past work
            # already recorded, which would bring its next due point forward.
            messages.append(('warning', _('Maintenance "%(name)s" was not changed: it was last '
                                          'done after this expense\'s date.')
                             % {'name': schedule.name}))
            continue
        mark_performed(schedule, expense.date, odometer)
        messages.append(('success', _('Maintenance "%(name)s" marked as completed')
                         % {'name': schedule.name}))

    if request.form.get('create_schedule') != 'on':
        return messages

    interval_distance = _positive_int(request.form.get('schedule_interval_distance'),
                                      MAX_INTERVAL_DISTANCE)
    interval_months = _positive_int(request.form.get('schedule_interval_months'),
                                    MAX_INTERVAL_MONTHS)
    if not interval_distance and not interval_months:
        messages.append(('warning', _('No maintenance schedule was created: give it an '
                                      'interval in distance, months or both.')))
        return messages

    name = (request.form.get('schedule_name') or '').strip() or expense.description
    schedule = MaintenanceSchedule(
        vehicle_id=vehicle.id,
        user_id=current_user.id,
        name=name[:100],
        maintenance_type=MAINTENANCE_TYPE_FOR_CATEGORY.get(expense.category, 'custom'),
        interval_months=interval_months,
        auto_remind=True,
    )
    schedule.vehicle = vehicle
    # The distance interval is entered in the vehicle's own unit, like the
    # reading beside it: engine hours, kilometres or miles (#282).
    if interval_distance:
        if vehicle.tracks_hours():
            schedule.interval_hours = interval_distance
        elif vehicle.get_effective_odometer_unit() == 'mi':
            schedule.interval_miles = interval_distance
        else:
            schedule.interval_km = interval_distance
    db.session.add(schedule)
    mark_performed(schedule, expense.date, odometer)
    messages.append(('success', _('Maintenance schedule "%(name)s" created') % {'name': schedule.name}))
    return messages


def _open_reminder(reminder_id, vehicle_ids, vehicle_id=None):
    """The outstanding reminder this expense is being logged against (#296).

    Returns None unless the reminder exists, is still open and belongs to a
    vehicle the user can see — and, once the expense's vehicle is known, to
    that same vehicle. Completing a reminder is a write to the reminders
    area, so an account that may not change reminders never gets the link.
    """
    if not reminder_id or not current_user.can_write('reminders'):
        return None

    reminder = db.session.get(Reminder, reminder_id)
    if reminder is None or reminder.is_completed:
        return None
    if reminder.vehicle_id not in vehicle_ids:
        return None
    if vehicle_id is not None and reminder.vehicle_id != vehicle_id:
        return None
    return reminder


# Columns the expense list can be sorted by (#421). Anything else in the
# ``sort`` query parameter falls back to the default, newest first.
SORT_COLUMNS = ('date', 'vehicle', 'category', 'description', 'odometer', 'cost')
DEFAULT_SORT = 'date'
DEFAULT_DIRECTION = 'desc'


def _sort_params():
    """The requested sort column and direction, whitelisted (#421)."""
    sort = request.args.get('sort', '').strip()
    direction = request.args.get('dir', '').strip().lower()
    if sort not in SORT_COLUMNS:
        sort, direction = DEFAULT_SORT, DEFAULT_DIRECTION
    if direction not in ('asc', 'desc'):
        direction = 'asc' if sort in ('vehicle', 'category', 'description') else 'desc'
    return sort, direction


def _sorted(query, sort, direction):
    """Apply the list ordering. Ties fall back to newest first, then id."""
    def ordered(column):
        return column.asc() if direction == 'asc' else column.desc()

    if sort == 'date':
        return query.order_by(ordered(Expense.date), ordered(Expense.id))

    if sort == 'vehicle':
        query = query.join(Vehicle, Vehicle.id == Expense.vehicle_id)
        keys = [ordered(func.lower(Vehicle.name)), ordered(Vehicle.id)]
    elif sort == 'category':
        # Order by the label the user reads, so each category's rows sit
        # together in the order the column shows them.
        labels = {key: str(label).lower() for key, label in EXPENSE_CATEGORIES}
        keys = [ordered(case(labels, value=Expense.category, else_=func.lower(Expense.category)))]
    elif sort == 'description':
        keys = [ordered(func.lower(Expense.description))]
    elif sort == 'odometer':
        # Expenses with no reading go last whichever way the column runs.
        keys = [Expense.odometer.is_(None), ordered(Expense.odometer)]
    else:  # cost
        keys = [ordered(Expense.cost)]
    return query.order_by(*keys, Expense.date.desc(), Expense.id.desc())


# The list's filter and sort parameters (#421). Edit and delete carry them
# as ``list_<key>`` so they cannot clash with the expense's own form fields
# (category, description), and return to the list as it was.
LIST_STATE_KEYS = ('vehicle', 'category', 'description', 'sort', 'dir')


def _list_params(source, prefix=''):
    """The non-empty list parameters in ``source``, keyed ``list_<key>``."""
    params = {}
    for key in LIST_STATE_KEYS:
        value = (source.get(prefix + key) or '').strip()
        if value:
            params['list_' + key] = value
    return params


def _back_to_list(source):
    """The expense list with the filters and sort the user left it with."""
    return url_for('expenses.index', **{key[len('list_'):]: value
                                        for key, value in _list_params(source, 'list_').items()})


@bp.route('/')
@login_required
def index():
    vehicles = selected_vehicles(current_user)
    vehicle_ids = [v.id for v in vehicles]

    # Apply column filters only after scoping to the selected, accessible vehicles.
    query = Expense.query.filter(
        Expense.vehicle_id.in_(vehicle_ids)
    )
    has_expenses = query.first() is not None
    # Keep list filters separate from vehicle_id, which the permission layer
    # interprets as the target of an edit/create operation.
    filter_vehicle_id = request.args.get('vehicle', '').strip()
    filter_category = request.args.get('category', '').strip()
    filter_description = request.args.get('description', '').strip()
    if filter_vehicle_id:
        query = query.filter(Expense.vehicle_id.in_(
            [v.id for v in vehicles if str(v.id) == filter_vehicle_id]))
    if filter_category:
        query = query.filter(Expense.category == filter_category)
    if filter_description:
        query = query.filter(Expense.description.icontains(filter_description, autoescape=True))
    sort, direction = _sort_params()
    expenses = _sorted(query, sort, direction).all()

    # Spend per vendor (#213)
    vendor_rows = query.with_entities(
        Expense.vendor, func.sum(Expense.cost), func.count(Expense.id)
    ).filter(
        Expense.vendor.isnot(None),
        Expense.vendor != '',
    ).group_by(Expense.vendor).order_by(func.sum(Expense.cost).desc()).all()

    return render_template('expenses/index.html', expenses=expenses, vehicles=vehicles,
                           has_expenses=has_expenses, categories=EXPENSE_CATEGORIES,
                           filter_vehicle_id=filter_vehicle_id, filter_category=filter_category,
                           filter_description=filter_description,
                           sort=sort, sort_dir=direction,
                           list_params=_list_params(request.args),
                           default_sort=(sort, direction) == (DEFAULT_SORT, DEFAULT_DIRECTION),
                           vendor_totals=vendor_rows,
                           expense_attachments=_attachments_by_expense([e.id for e in expenses]))


@bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    vehicles = current_user.get_writable_vehicles()

    if not vehicles:
        flash(_('Please add a vehicle first'), 'info')
        return redirect(url_for('vehicles.new'))

    if request.method == 'POST':
        vehicle_id = int(request.form.get('vehicle_id'))
        vehicle = db.get_or_404(Vehicle, vehicle_id)

        # Check access
        if vehicle not in vehicles:
            flash(_('Access denied'), 'error')
            return redirect(url_for('expenses.index'))

        date_str = request.form.get('date')
        date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.now().date()

        expense = Expense(
            vehicle_id=vehicle_id,
            user_id=current_user.id,
            date=date,
            category=request.form.get('category'),
            description=request.form.get('description'),
            cost=parse_decimal(request.form.get('cost')),
            odometer=parse_optional_float(request.form.get('odometer')),
            vendor=request.form.get('vendor'),
            notes=request.form.get('notes')
        )

        db.session.add(expense)

        # Optionally mark maintenance schedules as performed by this expense,
        # or start a new recurring one from it (#86, #387, #478).
        maintenance_messages = _apply_maintenance(expense, vehicle)

        # Optionally complete the reminder this expense was logged for
        # (#296), rolling a recurring reminder on to its next occurrence.
        reminder = _open_reminder(request.form.get('reminder_id', type=int),
                                  [v.id for v in vehicles], vehicle_id)
        reminder_message = complete_reminder(reminder) if reminder else None

        db.session.commit()

        # Handle attachment uploads (one or more)
        skipped = _save_attachments(expense, request.files.getlist('attachment'))
        db.session.commit()
        _flash_skipped_attachments(skipped)

        flash(_('Expense added successfully'), 'success')
        for category, message in maintenance_messages:
            flash(message, category)
        if reminder_message:
            flash(reminder_message, 'success')

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

        return redirect(url_for('expenses.index'))

    # Pre-select vehicle if provided
    selected_vehicle_id = request.args.get('vehicle_id', type=int) or current_user.default_vehicle_id

    vehicle_ids = [v.id for v in vehicles]

    # Logging the expense for a reminder pre-fills the form from it (#296)
    reminder = _open_reminder(request.args.get('reminder_id', type=int), vehicle_ids)
    if reminder:
        selected_vehicle_id = reminder.vehicle_id

    return render_template('expenses/form.html',
                           expense=None,
                           vehicles=vehicles,
                           categories=EXPENSE_CATEGORIES,
                           known_vendors=_known_vendors(vehicle_ids),
                           maintenance_schedules=_schedule_options(vehicle_ids),
                           reminder=reminder,
                           selected_vehicle_id=selected_vehicle_id)


@bp.route('/<int:expense_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(expense_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_writable_vehicles()

    # Check access
    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    if request.method == 'POST':
        # The form offers every vehicle, so a wrongly assigned expense can be
        # moved to the right one (#460). An inaccessible vehicle is ignored.
        new_vehicle_id = request.form.get('vehicle_id', type=int)
        if new_vehicle_id and new_vehicle_id != expense.vehicle_id:
            new_vehicle = db.session.get(Vehicle, new_vehicle_id)
            if new_vehicle in vehicles:
                expense.vehicle_id = new_vehicle_id
                expense.vehicle = new_vehicle

        try:
            date_str = request.form.get('date')
            expense.date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else expense.date
            expense.category = request.form.get('category')
            expense.description = request.form.get('description')
            expense.cost = parse_decimal(request.form.get('cost'))
            expense.odometer = parse_optional_float(request.form.get('odometer'))
            expense.vendor = request.form.get('vendor')
            expense.notes = request.form.get('notes')
        except (ValueError, TypeError):
            flash(_('Invalid data submitted. Please check the date and cost fields.'), 'error')
            return render_template('expenses/form.html',
                                   expense=expense,
                                   vehicles=vehicles,
                                   categories=EXPENSE_CATEGORIES,
                                   maintenance_schedules=_schedule_options([v.id for v in vehicles]),
                                   list_params=_list_params(request.form, 'list_'),
                                   selected_vehicle_id=expense.vehicle_id)

        maintenance_messages = _apply_maintenance(expense, expense.vehicle)

        # Handle attachment uploads (one or more)
        skipped = _save_attachments(expense, request.files.getlist('attachment'))

        db.session.commit()
        _flash_skipped_attachments(skipped)
        flash(_('Expense updated successfully'), 'success')
        for category, message in maintenance_messages:
            flash(message, category)

        # Redirect back to vehicle page if we came from there (#283)
        if request.form.get('return_to') == 'vehicle':
            return redirect(url_for('vehicles.view', vehicle_id=expense.vehicle_id))

        return redirect(_back_to_list(request.form))

    return render_template('expenses/form.html',
                           expense=expense,
                           vehicles=vehicles,
                           categories=EXPENSE_CATEGORIES,
                           maintenance_schedules=_schedule_options([v.id for v in vehicles]),
                           list_params=_list_params(request.args, 'list_'),
                           selected_vehicle_id=expense.vehicle_id)


@bp.route('/<int:expense_id>/delete', methods=['POST'])
@login_required
def delete(expense_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_all_vehicles()

    # Check access
    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    vehicle_id = expense.vehicle_id

    # Delete attachments
    for attachment in expense.attachments.all():
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.filename)
        if os.path.exists(file_path):
            os.remove(file_path)

    db.session.delete(expense)
    db.session.commit()
    flash(_('Expense deleted successfully'), 'success')

    # Redirect back to vehicle page if we came from there (#283)
    if request.args.get('return_to') == 'vehicle':
        return redirect(url_for('vehicles.view', vehicle_id=vehicle_id))

    return redirect(_back_to_list(request.form))


@bp.route('/<int:expense_id>/attachments/<int:attachment_id>/delete', methods=['POST'])
@login_required
def delete_attachment(expense_id, attachment_id):
    expense = db.get_or_404(Expense, expense_id)
    vehicles = current_user.get_all_vehicles()

    if expense.vehicle not in vehicles:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.index'))

    attachment = db.get_or_404(Attachment, attachment_id)
    if attachment.expense_id != expense_id:
        flash(_('Access denied'), 'error')
        return redirect(url_for('expenses.edit', expense_id=expense_id))

    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], attachment.filename)
    if os.path.exists(file_path):
        os.remove(file_path)

    db.session.delete(attachment)
    db.session.commit()
    flash(_('Attachment deleted'), 'success')
    return redirect(url_for('expenses.edit', expense_id=expense_id))
