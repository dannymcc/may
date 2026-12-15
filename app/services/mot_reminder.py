"""Keep an MOT reminder in step with the DVLA MOT expiry date (#386)."""
from flask_babel import gettext as _

from app import db
from app.models import Reminder

# MOT tests can be taken up to a month before expiry without losing the
# anniversary, so warn that far ahead.
MOT_NOTIFY_DAYS_BEFORE = 30


def sync_mot_reminder(vehicle, previous_expiry, user_id):
    """Create or move the vehicle's MOT reminder after a DVLA lookup.

    Deliberately conservative, since the user may already manage MOT
    reminders by hand:

    * a reminder (open or completed) already due on the expiry date means
      there is nothing to do — a completed one is never reopened or moved;
    * an open MOT reminder due on the *previous* DVLA expiry was tracking
      that date, so it moves to the new one rather than being duplicated;
    * any other open MOT reminder is the user's own and is left alone, and
      no second one is added beside it;
    * otherwise a one-off reminder is created, due on the expiry date. It is
      not recurring: the next DVLA refresh after the test supplies the next
      expiry date. A reminder the user deleted comes back on the next
      lookup, since the expiry it was for is still outstanding.

    Returns the reminder created or moved, or None. The caller commits.
    """
    expiry = vehicle.mot_expiry
    if expiry is None or vehicle.is_active is False:
        return None

    mot_reminders = Reminder.query.filter_by(vehicle_id=vehicle.id, reminder_type='mot')
    if mot_reminders.filter_by(due_date=expiry).first() is not None:
        return None

    open_reminders = mot_reminders.filter_by(is_completed=False)
    if previous_expiry is not None:
        tracking = open_reminders.filter_by(due_date=previous_expiry).order_by(Reminder.id).first()
        if tracking is not None:
            tracking.due_date = expiry
            tracking.notification_sent = False
            return tracking

    if open_reminders.first() is not None:
        return None

    reminder = Reminder(
        vehicle_id=vehicle.id,
        user_id=vehicle.owner_id or user_id,
        title=_('MOT due'),
        description=_('Added from the MOT expiry date held by the DVLA.'),
        reminder_type='mot',
        due_date=expiry,
        recurrence='none',
        notify_days_before=MOT_NOTIFY_DAYS_BEFORE,
    )
    db.session.add(reminder)
    return reminder
