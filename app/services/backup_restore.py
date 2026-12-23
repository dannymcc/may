"""Restore a May backup (JSON export or full ZIP backup) into an account.

The restore always *merges*: records are added to the account that is signed
in, and any record that already matches an existing one on its natural key is
skipped rather than duplicated. Existing measurement values are preserved;
merging a tire history can reconcile the order of readings on the same date.

The two-step flow in the UI (preview, then apply) uses the same code path:
``restore_backup(..., dry_run=True)`` does the whole thing inside the request's
transaction and rolls it back, so the preview counts are exactly what a real
restore would do.
"""
import json
import logging
import math
import os
import zipfile
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, date, time

from flask_babel import lazy_gettext as _l, gettext as _

from app import db
from app.models import (
    Vehicle, FuelLog, Expense, Trip, ChargingSession, Reminder,
    MaintenanceSchedule, MaintenanceEvent, RecurringExpense, Document, VehicleSpec,
    VehiclePart, FuelStation, FuelPriceHistory, Attachment, TireSet, TireFitment,
    Tire, TireMeasurement, TIRE_POSITIONS, Garage, OdometerReading,
)
from app.security import is_storable_upload
from app.utils import clean_currency_code, parse_exchange_rate

logger = logging.getLogger(__name__)

# Sections we know how to restore, in the order they are shown in the summary
SECTION_LABELS = {
    'vehicles': 'Vehicles',
    'garages': _l('Garages'),
    'odometer_readings': _l('Standalone readings'),
    'specifications': 'Specifications',
    'fuel_logs': 'Fuel logs',
    'expenses': 'Expenses',
    'trips': 'Trips',
    'charging_sessions': 'Charging sessions',
    'reminders': 'Reminders',
    'maintenance_schedules': 'Maintenance schedules',
    'maintenance_events': 'Maintenance History',
    'tire_sets': 'Tires',
    'tire_fitments': 'Fitting history',
    'tires': _l('Individual tires'),
    'tire_measurements': _l('Tread depth history'),
    'recurring_expenses': 'Recurring expenses',
    'documents': 'Documents',
    'parts': 'Parts',
    'attachments': 'Attachments',
    'fuel_stations': 'Fuel stations',
    'fuel_price_history': 'Fuel price history',
    'files': 'Uploaded files',
}


class BackupError(Exception):
    """Raised when a backup file cannot be read or is not a May backup."""


# ---------------------------------------------------------------------------
# Value parsing / normalisation
# ---------------------------------------------------------------------------

def _parse_date(value):
    if value in (None, ''):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).date()
    except ValueError:
        return None


def _parse_datetime(value):
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    # Stored columns are naive UTC
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(tz=None).replace(tzinfo=None)
    return parsed


def _parse_time(value):
    if value in (None, ''):
        return None
    if isinstance(value, time):
        return value
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return None


def _parse_bool(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_float(value):
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_starting_odometer(value):
    """Reject invalid backup baselines instead of restoring misleading distances."""
    if value is None or value == '':
        return None
    number = _parse_float(value)
    if isinstance(value, bool) or number is None or not math.isfinite(number) or number < 0:
        raise BackupError('Starting odometer must be a nonnegative finite number.')
    return number


def _parse_int(value):
    if value in (None, ''):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _parse_str(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_currency(value):
    """A three-letter currency code (#417); anything else is dropped."""
    try:
        return clean_currency_code(value)
    except (TypeError, ValueError):
        return None


def _parse_exchange_rate(value):
    """An exchange rate within range (#417); anything else is dropped."""
    try:
        return parse_exchange_rate(value)
    except (TypeError, ValueError):
        return None


PARSERS = {
    'currency': _parse_currency,
    'exchange_rate': _parse_exchange_rate,
    'date': _parse_date,
    'datetime': _parse_datetime,
    'time': _parse_time,
    'bool': _parse_bool,
    'float': _parse_float,
    'starting_odometer': _parse_starting_odometer,
    'int': _parse_int,
    'str': _parse_str,
}


def _normalise(value):
    """Make a value comparable between a backup record and a stored one."""
    if isinstance(value, str):
        return value.strip().lower() or None
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return round(value, 3)
    return value


def _key(values, key_fields):
    return tuple(_normalise(values.get(field)) for field in key_fields)


class Section:
    """How one kind of record is read from a backup and matched to existing rows."""

    def __init__(self, name, model, fields, key_fields, needs_file=False):
        self.name = name
        self.model = model
        self.fields = fields          # {column name: parser name}
        self.key_fields = key_fields  # columns forming the natural key
        self.needs_file = needs_file  # record is useless without its upload

    def parse(self, record):
        """Convert one backup record into column values, ignoring unknown keys."""
        values = {}
        for column, parser in self.fields.items():
            if column in record:
                values[column] = PARSERS[parser](record[column])
        return values

    def key_of_record(self, values):
        if self.name == 'odometer_readings':
            return tuple(values.get(field) for field in self.key_fields)
        return _key(values, self.key_fields)

    def key_of_row(self, row):
        return self.key_of_record({field: getattr(row, field, None) for field in self.key_fields})


VEHICLE_SECTION = Section(
    'vehicles', Vehicle,
    {
        'name': 'str', 'vehicle_type': 'str', 'make': 'str', 'model': 'str',
        'year': 'int', 'registration': 'str', 'vin': 'str',
        'tracking_unit': 'str', 'odometer_unit': 'str', 'fuel_type': 'str',
        'secondary_fuel_type': 'str', 'tank_capacity': 'float',
        'starting_odometer': 'starting_odometer',
        'custodian': 'str',
        'battery_capacity': 'float', 'is_active': 'bool', 'notes': 'str',
        'image_filename': 'str', 'mot_status': 'str', 'mot_expiry': 'date',
        'tax_status': 'str', 'tax_due': 'date', 'created_at': 'datetime',
    },
    key_fields=('name', 'make', 'model', 'year'),
)

# Child records, keyed by the section name used in the backup's vehicle blocks
VEHICLE_SECTIONS = [
    Section('odometer_readings', OdometerReading,
            {'date': 'date', 'reading': 'float', 'notes': 'str'},
            key_fields=('date', 'reading', 'notes')),
    Section('specifications', VehicleSpec,
            {'spec_type': 'str', 'label': 'str', 'value': 'str',
             'created_at': 'datetime'},
            key_fields=('spec_type', 'label')),
    Section('fuel_logs', FuelLog,
            {'date': 'date', 'odometer': 'float', 'odometer_confirmed': 'bool', 'volume': 'float',
             'price_per_unit': 'float', 'discount_per_unit': 'float',
             'discount_amount': 'float', 'total_cost': 'float', 'sales_tax': 'float',
             'original_currency': 'currency', 'exchange_rate': 'exchange_rate',
             'original_total_cost': 'float',
             'fuel_type': 'str', 'fuel_grade': 'str', 'fuel_distance': 'float', 'is_full_tank': 'bool',
             'is_missed': 'bool', 'station': 'str', 'notes': 'str',
             'created_at': 'datetime'},
            key_fields=('date', 'odometer', 'volume')),
    Section('expenses', Expense,
            {'date': 'date', 'category': 'str', 'description': 'str',
             'cost': 'float', 'odometer': 'float', 'vendor': 'str',
             'notes': 'str', 'created_at': 'datetime'},
            key_fields=('date', 'category', 'description', 'cost')),
    Section('trips', Trip,
            {'date': 'date', 'start_odometer': 'float', 'end_odometer': 'float',
             'start_fuel_level': 'float', 'end_fuel_level': 'float',
             'purpose': 'str', 'description': 'str', 'start_location': 'str',
             'end_location': 'str', 'notes': 'str', 'created_at': 'datetime'},
            key_fields=('date', 'start_odometer', 'end_odometer', 'purpose')),
    Section('charging_sessions', ChargingSession,
            {'date': 'date', 'start_time': 'time', 'end_time': 'time', 'end_date': 'date',
             'odometer': 'float', 'kwh_added': 'float', 'start_soc': 'int',
             'is_partial': 'bool', 'is_missed': 'bool',
             'end_soc': 'int', 'cost_per_kwh': 'float', 'total_cost': 'float',
             'charger_type': 'str', 'location': 'str', 'network': 'str',
             'notes': 'str', 'created_at': 'datetime'},
            key_fields=('date', 'start_time', 'odometer', 'kwh_added')),
    Section('reminders', Reminder,
            {'title': 'str', 'description': 'str', 'reminder_type': 'str',
             'due_date': 'date', 'recurrence': 'str',
             'recurrence_interval': 'int', 'notify_days_before': 'int',
             'notification_sent': 'bool', 'is_completed': 'bool',
             'completed_at': 'datetime', 'created_at': 'datetime'},
            key_fields=('title', 'reminder_type', 'due_date')),
    Section('maintenance_schedules', MaintenanceSchedule,
            {'name': 'str', 'maintenance_type': 'str', 'description': 'str',
             'interval_miles': 'int', 'interval_km': 'int',
             'interval_hours': 'int',
             'interval_months': 'int', 'last_performed_date': 'date',
             'last_performed_odometer': 'float', 'next_due_date': 'date',
             'next_due_odometer': 'float', 'estimated_cost': 'float',
             'auto_remind': 'bool', 'remind_days_before': 'int',
             'remind_miles_before': 'int', 'is_active': 'bool',
             'created_at': 'datetime'},
            key_fields=('name', 'maintenance_type')),
    Section('maintenance_events', MaintenanceEvent,
            {'name': 'str', 'maintenance_type': 'str', 'performed_date': 'date',
             'odometer': 'float', 'notes': 'str', 'created_at': 'datetime'},
            key_fields=('name', 'maintenance_type', 'performed_date', 'odometer')),
    Section('tire_sets', TireSet,
            {'name': 'str', 'tire_type': 'str', 'size': 'str', 'purchase_date': 'date',
             'purchase_odometer': 'float', 'cost': 'float', 'notes': 'str',
             'is_retired': 'bool', 'created_at': 'datetime',
             'tread_tracking': 'bool', 'tread_warning_mm': 'float', 'tread_replace_mm': 'float'},
            key_fields=('name', 'tire_type', 'size')),
    Section('recurring_expenses', RecurringExpense,
            {'name': 'str', 'category': 'str', 'description': 'str',
             'amount': 'float', 'vendor': 'str', 'frequency': 'str',
             'start_date': 'date', 'end_date': 'date', 'last_generated': 'date',
             'next_due': 'date', 'auto_create': 'bool',
             'notify_before_days': 'int', 'is_active': 'bool',
             'created_at': 'datetime'},
            key_fields=('name', 'category', 'start_date')),
    Section('documents', Document,
            {'title': 'str', 'document_type': 'str', 'description': 'str',
             'filename': 'str', 'original_filename': 'str', 'file_type': 'str',
             'file_size': 'int', 'issue_date': 'date', 'expiry_date': 'date',
             'reference_number': 'str', 'remind_before_expiry': 'bool',
             'remind_days': 'int', 'created_at': 'datetime'},
            key_fields=('title', 'document_type', 'filename'),
            needs_file=True),
    Section('parts', VehiclePart,
            {'name': 'str', 'part_type': 'str', 'specification': 'str',
             'quantity': 'float', 'unit': 'str', 'part_number': 'str',
             'supplier_url': 'str', 'notes': 'str', 'created_at': 'datetime',
             'updated_at': 'datetime'},
            key_fields=('name', 'part_type', 'part_number')),
]

ATTACHMENT_SECTION = Section(
    'attachments', Attachment,
    {'filename': 'str', 'original_filename': 'str', 'file_type': 'str',
     'file_size': 'int', 'description': 'str', 'created_at': 'datetime'},
    key_fields=('filename',),
    needs_file=True,
)

STATION_SECTION = Section(
    'fuel_stations', FuelStation,
    {'name': 'str', 'brand': 'str', 'address': 'str', 'city': 'str',
     'postcode': 'str', 'latitude': 'float', 'longitude': 'float',
     'notes': 'str', 'is_favorite': 'bool', 'times_used': 'int',
     'last_used': 'datetime', 'created_at': 'datetime'},
    key_fields=('name', 'address', 'postcode'),
)

PRICE_SECTION = Section(
    'fuel_price_history', FuelPriceHistory,
    {'date': 'date', 'fuel_type': 'str', 'price_per_unit': 'float',
     'created_at': 'datetime'},
    key_fields=('date', 'fuel_type', 'price_per_unit'),
)


# ---------------------------------------------------------------------------
# Reading the uploaded file
# ---------------------------------------------------------------------------

def read_backup(path):
    """Read a backup from disk.

    Accepts either a JSON export (``may_backup_*.json``) or a full backup
    ZIP (``may_full_backup_*.zip``) containing ``data.json``.

    Returns ``(data, zip_path)`` where ``zip_path`` is None for JSON backups.
    Raises :class:`BackupError` if the file is not a May backup.
    """
    if zipfile.is_zipfile(path):
        try:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
                if 'data.json' not in names:
                    raise BackupError(
                        'This ZIP does not contain a data.json file, so it is '
                        'not a May full backup.'
                    )
                raw = zf.read('data.json')
        except zipfile.BadZipFile as exc:
            raise BackupError('The uploaded ZIP file could not be read.') from exc
        data = _load_json(raw)
        return _validate(data), path

    with open(path, 'rb') as handle:
        raw = handle.read()
    data = _load_json(raw)
    return _validate(data), None


def _load_json(raw):
    try:
        return json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError('The file is not valid JSON.') from exc


def _validate(data):
    if not isinstance(data, dict):
        raise BackupError('The file does not contain a May backup.')
    if 'vehicles' not in data and 'fuel_stations' not in data:
        raise BackupError(
            'This does not look like a May backup — no vehicles or fuel '
            'stations were found. Use the JSON or full backup file produced '
            'by the export page.'
        )
    return data


def describe_backup(data):
    """Human-readable details about where a backup came from."""
    info = data.get('export_info') or {}
    return {
        'exported_at': info.get('exported_at'),
        'username': info.get('username'),
        'app_version': info.get('app_version'),
        'backup_type': info.get('backup_type') or 'json',
    }


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------

def _new_summary():
    return {name: {'added': 0, 'skipped': 0} for name in SECTION_LABELS}


def _zip_upload_names(zip_path, refused=None):
    """Names of the files stored under uploads/ in a full backup ZIP.

    Names left out because of their file type are added to ``refused``.
    """
    if not zip_path:
        return {}
    available = {}
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            if not name.startswith('uploads/') or name.endswith('/'):
                continue
            base = name[len('uploads/'):]
            # The export writes every upload as a plain name directly under
            # uploads/, so anything with a path in it is not ours to restore.
            if not base or '/' in base or '\\' in base or base in ('.', '..'):
                continue
            # Restoring must not store a file type that uploading would refuse.
            if not is_storable_upload(base):
                if refused is not None:
                    refused.append(base)
                continue
            available[base] = name
    return available


def restore_backup(data, user, zip_path=None, upload_folder=None, dry_run=False):
    """Merge a backup into ``user``'s account.

    A record whose natural key already exists is counted as skipped. Existing
    measurement values are preserved. Inserting a missing tread measurement can
    update the ordering metadata of retained readings on the same date.
    With ``dry_run``, all changes, including ordering updates, are rolled back.
    """
    summary = _new_summary()
    summary['vehicle_details'] = []
    summary['warnings'] = []
    refused = []
    available_files = _zip_upload_names(zip_path, refused)
    if refused:
        names = ', '.join(refused[:10]) + (', …' if len(refused) > 10 else '')
        summary['warnings'].append(_('These files were not saved because the file type is not '
                                     'supported: %(names)s') % {'names': names})

    try:
        _restore_vehicles(data, user, summary, available_files)
        _restore_stations(data, user, summary)
        _copy_files(zip_path, available_files, upload_folder, summary,
                    dry_run=dry_run)
        if dry_run:
            db.session.rollback()
        else:
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    summary['total_added'] = sum(
        counts['added'] for name, counts in summary.items()
        if name in SECTION_LABELS
    )
    summary['total_skipped'] = sum(
        counts['skipped'] for name, counts in summary.items()
        if name in SECTION_LABELS
    )
    return summary


def _vehicle_match(vehicle_values, existing):
    """Find an existing vehicle for a backup vehicle.

    VIN and registration are stable identifiers, so they win; otherwise fall
    back to name/make/model/year.
    """
    for field in ('vin', 'registration'):
        value = _normalise(vehicle_values.get(field))
        if value:
            for row in existing:
                if _normalise(getattr(row, field, None)) == value:
                    return row
    key = VEHICLE_SECTION.key_of_record(vehicle_values)
    for row in existing:
        if VEHICLE_SECTION.key_of_row(row) == key:
            return row
    return None


def _restore_garage(raw, user, garage_map, summary):
    from uuid import uuid5, NAMESPACE_URL
    name = str(raw.get('name') or '').strip()[:100]
    if not name:
        return None
    identity = str(raw.get('identity') or '')[:36]
    key = identity or name
    if key in garage_map:
        return garage_map[key]
    garage = Garage.query.filter_by(identity=identity, owner_id=user.id).first() if identity else None
    target_identity = identity
    if garage is None and identity:
        # A stable namespace records the source/recipient association in the
        # opaque identity itself. Find an owned copy before allocating: earlier
        # copies may have been transferred and then deleted, leaving gaps.
        prefix = uuid5(NAMESPACE_URL, f'may-restore:{user.id}:{identity}').hex[:24] + '-'
        copies = Garage.query.filter(Garage.identity.startswith(prefix)).all()
        garage = next((copy for copy in copies if copy.owner_id == user.id), None)
        if garage is None and (copies or Garage.query.filter_by(identity=identity).first()):
            occupied = {copy.identity for copy in copies}
            suffix = 0
            while prefix + format(suffix, '011x') in occupied:
                suffix += 1
            target_identity = prefix + format(suffix, '011x')
    if garage is None:
        garage = Garage(owner_id=user.id, name=name)
        if target_identity and Garage.query.filter_by(identity=target_identity).first() is None:
            garage.identity = target_identity
        db.session.add(garage)
        db.session.flush()
        summary['garages']['added'] += 1
    else:
        summary['garages']['skipped'] += 1
    garage_map[key] = garage
    if raw.get('members'):
        warning = _('Review garage members after restore. Access is not granted automatically.')
        if warning not in summary['warnings']:
            summary['warnings'].append(warning)
    return garage


def _restore_vehicles(data, user, summary, available_files):
    garage_map = {}
    for raw_garage in data.get('garages') or []:
        if isinstance(raw_garage, dict):
            _restore_garage(raw_garage, user, garage_map, summary)
    existing_vehicles = list(
        Vehicle.query.filter_by(owner_id=user.id).all()
    )

    for raw_vehicle in data.get('vehicles') or []:
        if not isinstance(raw_vehicle, dict):
            continue
        values = VEHICLE_SECTION.parse(raw_vehicle)
        if not values.get('name'):
            values['name'] = 'Restored Vehicle'
        if not values.get('vehicle_type'):
            values['vehicle_type'] = 'car'

        vehicle = _vehicle_match(values, existing_vehicles)
        detail = {'name': values['name'], 'sections': {}}
        if vehicle is None:
            # Preserve the source meter unit when moving between accounts.
            source_unit = raw_vehicle.get('effective_odometer_unit') or (data.get('user_preferences') or {}).get('distance_unit')
            if not values.get('odometer_unit') and source_unit in ('km', 'mi') and values.get('tracking_unit') != 'hours':
                values['odometer_unit'] = source_unit
            if not values.get('image_filename') or (
                    values['image_filename'] not in available_files):
                values['image_filename'] = None
            vehicle = Vehicle(owner_id=user.id, **values)
            db.session.add(vehicle)
            db.session.flush()
            existing_vehicles.append(vehicle)
            summary['vehicles']['added'] += 1
            detail['status'] = 'new'
        else:
            if raw_vehicle.get('odometer_readings'):
                source_unit = raw_vehicle.get('odometer_unit') or raw_vehicle.get('effective_odometer_unit') or (data.get('user_preferences') or {}).get('distance_unit')
                source_hours = raw_vehicle.get('tracking_unit') == 'hours'
                if source_hours != vehicle.tracks_hours() or (not source_hours and source_unit in ('km', 'mi') and source_unit != vehicle.get_effective_odometer_unit()):
                    raise BackupError('Cannot merge standalone readings with incompatible meter units. Restore into a separate vehicle or use matching units.')
            if not user.can_write_vehicle(vehicle):
                raise BackupError('Cannot restore records into a read-only garage vehicle.')
            summary['vehicles']['skipped'] += 1
            detail['status'] = 'existing'

        # Existing vehicles retain their grouping and memberships on merge.
        if detail['status'] == 'new' and isinstance(raw_vehicle.get('garage'), dict):
            vehicle.garage = _restore_garage(raw_vehicle['garage'], user, garage_map, summary)
        for section in VEHICLE_SECTIONS:
            added, skipped, (attach_added, attach_skipped) = _restore_child_records(
                section, raw_vehicle.get(section.name) or [], vehicle, user,
                available_files, summary['tire_fitments'], summary
            )
            summary[section.name]['added'] += added
            summary[section.name]['skipped'] += skipped
            summary['attachments']['added'] += attach_added
            summary['attachments']['skipped'] += attach_skipped
            if added or skipped:
                detail['sections'][section.name] = {'added': added, 'skipped': skipped}

        added, skipped = _restore_attachments(
            raw_vehicle.get('attachments') or [], vehicle, user,
            available_files, owner_field='vehicle_id', owner_id=vehicle.id
        )
        summary['attachments']['added'] += added
        summary['attachments']['skipped'] += skipped
        if added or skipped:
            detail['sections']['attachments'] = {'added': added, 'skipped': skipped}

        summary['vehicle_details'].append(detail)


def _existing_keys(section, vehicle_id):
    query = section.model.query.filter_by(vehicle_id=vehicle_id)
    return {section.key_of_row(row) for row in query.all()}


ATTACHMENT_OWNERS = {'fuel_logs': 'fuel_log_id', 'expenses': 'expense_id'}


def _restore_fitments(tire_set, records, counts):
    """Restore fitting history with axle identity, without duplicating periods."""
    db.session.flush()
    for raw in records:
        if not isinstance(raw, dict):
            continue
        axle = raw.get('axle', 'all')
        fitted_date = _parse_date(raw.get('fitted_date'))
        fitted_odometer = PARSERS['float'](raw.get('fitted_odometer'))
        if (axle not in ('all', 'front', 'rear') or fitted_date is None or fitted_odometer is None
                or not math.isfinite(fitted_odometer) or fitted_odometer < 0):
            counts['skipped'] += 1
            continue
        values = dict(axle=axle, fitted_date=fitted_date, fitted_odometer=fitted_odometer,
                      removed_date=_parse_date(raw.get('removed_date')),
                      removed_odometer=PARSERS['float'](raw.get('removed_odometer')))
        removed = values['removed_odometer']
        if ((removed is not None and (not math.isfinite(removed) or removed < fitted_odometer))
                or (values['removed_date'] is not None and values['removed_date'] < fitted_date)):
            counts['skipped'] += 1
            continue
        existing = tire_set.fitments.filter_by(axle=axle, fitted_date=fitted_date,
                                               fitted_odometer=fitted_odometer).first()
        conflict = None
        if removed is None:
            overlaps = db.or_(TireFitment.tire_set_id == tire_set.id, TireFitment.axle == 'all',
                              TireFitment.axle == axle) if axle != 'all' else db.true()
            conflict = TireFitment.query.join(TireSet).filter(
                TireSet.vehicle_id == tire_set.vehicle_id,
                TireFitment.removed_odometer.is_(None), overlaps).first()
        if existing is not None or conflict is not None:
            counts['skipped'] += 1
        else:
            db.session.add(TireFitment(tire_set_id=tire_set.id, **values))
            counts['added'] += 1


def _restore_child_records(section, records, vehicle, user, available_files, fitment_counts, summary):
    """Add a vehicle's child records, skipping ones that already exist.

    Returns ``(added, skipped, attachments)`` where ``attachments`` is the
    ``(added, skipped)`` pair for any attachments hanging off these records.
    """
    added = skipped = 0
    attach_added = attach_skipped = 0
    seen = _existing_keys(section, vehicle.id)
    owner_field = ATTACHMENT_OWNERS.get(section.name)

    for record in records:
        if not isinstance(record, dict):
            continue
        values = section.parse(record)
        if section.name == 'odometer_readings':
            reading = values.get('reading')
            if values.get('date') is None or reading is None or not math.isfinite(reading) or not 0 <= reading <= 99999999:
                raise BackupError('Invalid standalone meter reading in backup.')
        if section.name == 'tire_sets':
            warning, replace = values.get('tread_warning_mm'), values.get('tread_replace_mm')
            if (any(v is not None and (not math.isfinite(v) or not 0 <= v <= 100)
                    for v in (warning, replace))
                    or (warning is not None and replace is not None and warning < replace)):
                skipped += 1
                continue
        if section.name == 'maintenance_events':
            schedules = vehicle.maintenance_schedules.filter_by(
                name=values.get('name'), maintenance_type=values.get('maintenance_type')).all()
            if len(schedules) == 1:
                values['schedule_id'] = schedules[0].id
        if section.name == 'fuel_logs' and 'odometer_confirmed' not in values:
            values['odometer_confirmed'] = bool(values.get('odometer'))
        if section.needs_file:
            filename = values.get('filename')
            if not filename or filename not in available_files:
                # Without the uploaded file the record would point at nothing
                skipped += 1
                continue
        key = section.key_of_record(values)
        if key in seen:
            skipped += 1
            if section.name == 'tire_sets':
                existing = next(row for row in vehicle.tire_sets.all()
                                if section.key_of_row(row) == key)
                _restore_fitments(existing, record.get('fitments') or [], fitment_counts)
                _restore_tires(existing, record.get('tires') or [], summary)
            if owner_field:
                # The record is already here, so its attachments may be too;
                # they are counted as skipped rather than duplicated.
                attach_skipped += len(record.get('attachments') or [])
            continue

        row = section.model(vehicle_id=vehicle.id, **values)
        if section.name == 'charging_sessions':
            try:
                if record.get('end_date') and values.get('end_date') is None:
                    raise ValueError('Invalid charging end date')
                row.validate_timing()
            except ValueError as error:
                raise BackupError(str(error)) from None
        if hasattr(section.model, 'user_id'):
            row.user_id = user.id
        db.session.add(row)
        seen.add(key)
        added += 1
        if section.name == 'tire_sets':
            _restore_fitments(row, record.get('fitments') or [], fitment_counts)
            _restore_tires(row, record.get('tires') or [], summary)

        if owner_field and record.get('attachments'):
            db.session.flush()
            sub_added, sub_skipped = _restore_attachments(
                record['attachments'], vehicle, user, available_files,
                owner_field=owner_field, owner_id=row.id
            )
            attach_added += sub_added
            attach_skipped += sub_skipped

    return added, skipped, (attach_added, attach_skipped)


def _restore_attachments(records, vehicle, user, available_files,
                         owner_field='vehicle_id', owner_id=None):
    added = skipped = 0
    section = ATTACHMENT_SECTION
    existing = {
        section.key_of_row(row)
        for row in Attachment.query.filter_by(**{owner_field: owner_id}).all()
    }

    for record in records:
        if not isinstance(record, dict):
            continue
        values = section.parse(record)
        filename = values.get('filename')
        if not filename or filename not in available_files:
            skipped += 1
            continue
        if not values.get('original_filename'):
            values['original_filename'] = filename
        key = section.key_of_record(values)
        if key in existing:
            skipped += 1
            continue
        db.session.add(Attachment(**{owner_field: owner_id}, **values))
        existing.add(key)
        added += 1

    return added, skipped


def _restore_stations(data, user, summary):
    existing = list(FuelStation.query.filter_by(user_id=user.id).all())
    seen = {STATION_SECTION.key_of_row(row) for row in existing}
    # Old station id -> station row, so price history can be reattached
    station_by_old_id = {}
    station_by_name = {
        _normalise(row.name): row for row in existing if row.name
    }

    for record in data.get('fuel_stations') or []:
        if not isinstance(record, dict):
            continue
        values = STATION_SECTION.parse(record)
        if not values.get('name'):
            continue
        key = STATION_SECTION.key_of_record(values)
        if key in seen:
            summary['fuel_stations']['skipped'] += 1
            match = next(
                (row for row in existing
                 if STATION_SECTION.key_of_row(row) == key), None
            )
            if match is not None and record.get('id') is not None:
                station_by_old_id[record['id']] = match
            continue
        station = FuelStation(user_id=user.id, **values)
        db.session.add(station)
        db.session.flush()
        existing.append(station)
        seen.add(key)
        station_by_name.setdefault(_normalise(station.name), station)
        if record.get('id') is not None:
            station_by_old_id[record['id']] = station
        summary['fuel_stations']['added'] += 1

    _restore_price_history(data, user, summary, station_by_old_id, station_by_name)


def _restore_price_history(data, user, summary, station_by_old_id, station_by_name):
    seen_by_station = {}

    for record in data.get('fuel_price_history') or []:
        if not isinstance(record, dict):
            continue
        station = station_by_old_id.get(record.get('station_id'))
        if station is None:
            station = station_by_name.get(_normalise(record.get('station_name')))
        if station is None:
            summary['fuel_price_history']['skipped'] += 1
            continue

        if station.id not in seen_by_station:
            seen_by_station[station.id] = {
                PRICE_SECTION.key_of_row(row)
                for row in FuelPriceHistory.query.filter_by(
                    station_id=station.id).all()
            }
        seen = seen_by_station[station.id]

        values = PRICE_SECTION.parse(record)
        key = PRICE_SECTION.key_of_record(values)
        if key in seen:
            summary['fuel_price_history']['skipped'] += 1
            continue
        db.session.add(FuelPriceHistory(
            station_id=station.id, user_id=user.id, **values))
        seen.add(key)
        summary['fuel_price_history']['added'] += 1


def _copy_files(zip_path, available_files, upload_folder, summary, dry_run=False):
    """Copy uploaded files out of a full backup ZIP into the uploads folder.

    Files already present are left alone — upload names are UUID-prefixed, so
    a clash means the same file has been restored before.
    """
    if not zip_path or not available_files or not upload_folder:
        return

    if not dry_run:
        os.makedirs(upload_folder, exist_ok=True)

    with zipfile.ZipFile(zip_path) as zf:
        for base, name in available_files.items():
            target = os.path.join(upload_folder, base)
            if os.path.exists(target):
                summary['files']['skipped'] += 1
                continue
            if dry_run:
                summary['files']['added'] += 1
                continue
            try:
                with zf.open(name) as source, open(target, 'wb') as dest:
                    dest.write(source.read())
                summary['files']['added'] += 1
            except (KeyError, OSError) as exc:
                logger.warning('Backup restore: could not write %s: %s', base, exc)
                summary['files']['skipped'] += 1


def _restore_tires(tire_set, records, summary):
    """Restore stable tire identities and measurements, including on repeat imports."""
    from uuid import UUID
    if not isinstance(records, list):
        summary['tires']['skipped'] += 1
        return
    db.session.flush()
    pending = []
    for raw in records:
        if not isinstance(raw, dict):
            continue
        label = _parse_str(raw.get('label'))
        try:
            identity = UUID(raw.get('identity')).hex
        except (ValueError, TypeError, AttributeError):
            summary['tires']['skipped'] += 1
            continue
        if not label or len(label) > 100:
            summary['tires']['skipped'] += 1
            continue
        tire = Tire.query.filter_by(tire_set_id=tire_set.id, identity=identity).first()
        if tire is None and any(t.label == label for t in tire_set.tires):
            summary['tires']['skipped'] += 1
            continue
        if tire is None:
            tire = Tire(tire_set=tire_set, identity=identity, label=label)
            db.session.add(tire)
            db.session.flush()
            summary['tires']['added'] += 1
        else:
            summary['tires']['skipped'] += 1
        measurements = raw.get('measurements') or []
        if not isinstance(measurements, list):
            summary['tire_measurements']['skipped'] += 1
            continue
        for index, record in enumerate(measurements):
            if not isinstance(record, dict):
                continue
            measured_date = _parse_date(record.get('measured_date'))
            depth = _parse_float(record.get('depth_mm'))
            odometer = _parse_float(record.get('odometer'))
            position = record.get('position', '')
            if (measured_date is None or depth is None or not math.isfinite(depth)
                    or isinstance(record.get('depth_mm'), bool) or not 0 <= depth <= 100
                    or not isinstance(position, str) or position not in dict(TIRE_POSITIONS)
                    or isinstance(record.get('odometer'), bool)
                    or (record.get('odometer') not in (None, '') and odometer is None)
                    or (odometer is not None and (not math.isfinite(odometer) or odometer < 0))):
                summary['tire_measurements']['skipped'] += 1
                continue
            values = dict(measured_date=measured_date, depth_mm=depth,
                          odometer=odometer, position=position)
            order = record.get('order')
            has_order = type(order) is int and order > 0
            # Earlier backups list each tire's readings newest first. Modern
            # backups also carry an order key to preserve ties across tires.
            key = (measured_date, has_order, order if has_order else -index)
            pending.append((key, tire.id, values))

    if pending:
        _merge_tread_measurements(tire_set, pending, summary['tire_measurements'])


def _merge_tread_measurements(tire_set, pending, counts):
    incoming_by_day = defaultdict(dict)
    for _, tire_id, values in sorted(pending, key=lambda item: item[0]):
        incoming = incoming_by_day[values['measured_date']]
        key = (tire_id, values['depth_mm'], values['odometer'], values['position'])
        if incoming.pop(key, None) is not None:
            counts['skipped'] += 1
        # Keep the last occurrence of an equal reading in its original position.
        incoming[key] = values

    existing_by_day = defaultdict(list)
    existing = (TireMeasurement.query.join(Tire)
                .filter(Tire.tire_set_id == tire_set.id)
                .order_by(TireMeasurement.measured_date,
                          TireMeasurement.effective_day_order, TireMeasurement.id))
    for reading in existing:
        if reading.measured_date in incoming_by_day:
            existing_by_day[reading.measured_date].append(reading)

    for day, incoming in incoming_by_day.items():
        existing = existing_by_day[day]
        anchor_positions = _tread_anchor_positions(existing, incoming)

        insertions = defaultdict(list)
        waiting = []
        after_last_anchor = 0
        for key, values in incoming.items():
            position = anchor_positions.get(key)
            if position is None:
                reading = TireMeasurement(tire_id=key[0], **values)
                db.session.add(reading)
                waiting.append(reading)
                counts['added'] += 1
                continue
            counts['skipped'] += 1
            if waiting:
                insertions[position].extend(waiting)
                waiting = []
            after_last_anchor = position + 1

        # Insert missing readings before their next shared observation, or
        # after their last shared observation when the backup has no next one.
        # The destination list stays in order even if backup anchors disagree.
        if waiting:
            insertions[after_last_anchor].extend(waiting)
        if not insertions:
            continue
        merged = []
        for position, reading in enumerate(existing):
            merged.extend(insertions.get(position, ()))
            merged.append(reading)
        merged.extend(insertions.get(len(existing), ()))
        for order, reading in enumerate(merged, 1):
            reading.day_order = order


def _tread_anchor_positions(existing, incoming):
    """Match shared readings in backup order when the destination allows it."""
    occurrences = defaultdict(list)
    for index, row in enumerate(existing):
        key = (row.tire_id, row.depth_mm, row.odometer, row.position)
        occurrences[key].append(index)

    anchors = {}
    next_position = 0
    for key in incoming:
        positions = occurrences.get(key)
        if not positions:
            continue
        occurrence = bisect_left(positions, next_position)
        if occurrence == len(positions):
            # The two timelines disagree. Use the first matching anchors and
            # leave the destination's existing chronology intact.
            return {key: positions[0] for key, positions in occurrences.items()}
        anchors[key] = positions[occurrence]
        next_position = positions[occurrence] + 1
    return anchors
