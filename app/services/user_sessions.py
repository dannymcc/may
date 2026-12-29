"""Browser sign-ins that the server can end.

Flask keeps the session in a signed cookie, so clearing it on logout only
affects the browser that asked: a copy would keep working. Each sign-in
therefore gets a random token with a row in ``user_sessions``. The session and
remember-me cookies both carry that token, and stop working once the row goes.
"""
import secrets
from datetime import timedelta

from flask import current_app, request, session
from flask_login import current_user, login_user, logout_user

from app import db
from app.models import UserSession
from app.utils import utcnow

# As long as Flask-Login's remember-me cookie lasts by default.
SESSION_LIFETIME = timedelta(days=365)

# Where Flask-Login keeps the value it hands to the user loader. It copies the
# same value into the remember-me cookie at the end of the request.
_LOGIN_KEY = '_user_id'


def load_session_user(token):
    """Flask-Login user loader: the account a session token belongs to, if any."""
    record = db.session.get(UserSession, token)
    if record is None or record.created_at < utcnow() - SESSION_LIFETIME:
        return None
    return record.user


def _revoke_current():
    # Loading the user first moves a remember-me cookie's token into the session.
    if current_user.is_authenticated:
        UserSession.query.filter_by(token=session.get(_LOGIN_KEY)).delete()


def start_session(user, remember=False):
    """Sign ``user`` in on this browser, replacing any sign-in it already has.

    Use this rather than ``login_user``, whose cookie the loader would reject.
    """
    _revoke_current()
    UserSession.query.filter(UserSession.created_at < utcnow() - SESSION_LIFETIME).delete()
    token = secrets.token_urlsafe(32)
    db.session.add(UserSession(token=token, user_id=user.id))
    db.session.commit()
    login_user(user, remember=remember)
    session[_LOGIN_KEY] = token


def renew_session(user):
    """Keep this browser signed in after its user changed their own password."""
    cookie_name = current_app.config.get('REMEMBER_COOKIE_NAME', 'remember_token')
    start_session(user, remember=cookie_name in request.cookies)


def end_session():
    """Sign this browser out. Other devices stay signed in."""
    _revoke_current()
    db.session.commit()
    logout_user()
