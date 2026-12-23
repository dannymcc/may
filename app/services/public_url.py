"""Which address may appear in links that May emails out.

The Host header comes from whoever made the request. Password reset is open to
anonymous visitors, so building its link from that header would let anyone send
a user a genuine email that hands their reset token to another site.
"""
import json

from flask import current_app, request, url_for
from flask_login import current_user

SETTING = 'admin_hosts'
MAX_HOSTS = 50


def _admin_hosts():
    from app.models import AppSettings
    try:
        hosts = json.loads(AppSettings.get(SETTING) or '[]')
    except ValueError:
        return []
    return [host for host in hosts if isinstance(host, str)] if isinstance(hosts, list) else []


def remember_admin_host():
    """``before_request`` hook noting the hosts administrators use May on.

    The session cookie is bound to the host the administrator signed in on, so
    a signed-in administrator's request vouches for its Host header.
    """
    if not request.endpoint or request.endpoint == 'static' or current_app.config.get('PUBLIC_URL'):
        return None
    seen = current_app.extensions.setdefault('may_admin_hosts', set())
    host = request.host.lower()
    if host in seen or not (current_user.is_authenticated and current_user.is_admin):
        return None

    from sqlalchemy.exc import SQLAlchemyError
    from app import db
    from app.models import AppSettings
    try:
        hosts = _admin_hosts()
        if host not in hosts:
            AppSettings.set(SETTING, json.dumps((hosts + [host])[-MAX_HOSTS:]))
        # Another worker may have replaced the list meanwhile; if so, the next
        # request adds this host again.
        if host in _admin_hosts():
            seen.add(host)
    except SQLAlchemyError:
        # Another worker may be creating the same setting; the next request retries.
        db.session.rollback()
    return None


def trusted_external_url(endpoint, **values):
    """An absolute URL safe to email, or None if this host is not known."""
    path = url_for(endpoint, _external=False, **values)
    public_url = current_app.config.get('PUBLIC_URL') or ''
    if public_url.lower().startswith(('http://', 'https://')):
        return public_url.rstrip('/') + path
    if request.host.lower() in _admin_hosts():
        return f'{request.scheme}://{request.host}{path}'
    return None
