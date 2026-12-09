"""Sign-in through an OpenID Connect provider (Authelia, Authentik, Keycloak, ...).

Accounts are matched on the token's ``sub``. The first sign-in links an
existing account by email only when the provider vouches for the address
(``email_verified``); linking on an unverified address would let anyone who
can set their email at the provider take over the matching May account.
"""
import re
import secrets

import requests

from authlib.integrations.flask_client import OAuth
from authlib.integrations.base_client.errors import OAuthError
from flask import Blueprint, abort, current_app, flash, redirect, request, session, url_for
from flask_babel import gettext as _
from flask_login import login_user, current_user
from sqlalchemy import func

from app import db
from app.models import User
from app.security import get_safe_redirect_url

bp = Blueprint('oidc', __name__, url_prefix='/auth/oidc')

_NEXT_KEY = 'oidc_next'


def oidc_enabled(app=None):
    app = app or current_app
    return 'may_oidc' in app.extensions


def init_app(app):
    cfg = app.config
    if not (cfg.get('OIDC_ISSUER') and cfg.get('OIDC_CLIENT_ID') and cfg.get('OIDC_CLIENT_SECRET')):
        return
    oauth = OAuth(app)
    oauth.register(
        'provider',
        client_id=cfg['OIDC_CLIENT_ID'],
        client_secret=cfg['OIDC_CLIENT_SECRET'],
        server_metadata_url=f"{cfg['OIDC_ISSUER']}/.well-known/openid-configuration",
        client_kwargs={'scope': cfg.get('OIDC_SCOPES', 'openid email profile'), 'code_challenge_method': 'S256'},
    )
    app.extensions['may_oidc'] = oauth

    @app.context_processor
    def inject_oidc():
        return {
            'OIDC_ENABLED': True,
            'OIDC_PROVIDER_NAME': cfg.get('OIDC_PROVIDER_NAME', 'SSO'),
            'PASSWORD_LOGIN_DISABLED': cfg.get('OIDC_DISABLE_PASSWORD_LOGIN', False),
        }


def password_login_disabled():
    return oidc_enabled() and current_app.config.get('OIDC_DISABLE_PASSWORD_LOGIN', False)


def _client():
    if not oidc_enabled():
        abort(404)
    return current_app.extensions['may_oidc'].provider


@bp.route('/login')
def login():
    client = _client()
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    session[_NEXT_KEY] = get_safe_redirect_url(request.args.get('next'), default=None)
    redirect_uri = current_app.config.get('OIDC_REDIRECT_URI') or url_for('oidc.callback', _external=True)
    try:
        return client.authorize_redirect(redirect_uri)
    except requests.RequestException as e:
        return _provider_unreachable(e)


@bp.route('/callback')
def callback():
    client = _client()
    try:
        token = client.authorize_access_token()
        claims = token.get('userinfo') or client.userinfo(token=token)
    except OAuthError as e:
        current_app.logger.warning(f'OIDC sign-in failed: {e.error}')
        flash(_('Single sign-on failed. Please try again.'), 'error')
        return redirect(url_for('auth.login'))
    except requests.RequestException as e:
        return _provider_unreachable(e)

    user, error = _resolve_user(claims)
    if error:
        current_app.logger.warning(f"OIDC sign-in refused for sub={claims.get('sub')}: {error}")
        flash(error, 'error')
        return redirect(url_for('auth.login'))

    _sync_admin(user, claims)
    db.session.commit()
    login_user(user)

    from app.routes.auth import get_start_page_url
    return redirect(session.pop(_NEXT_KEY, None) or get_start_page_url(user))


def _provider_unreachable(error):
    current_app.logger.warning(f'OIDC provider unreachable: {error!r}')
    flash(_('The sign-in provider could not be reached. Please try again.'), 'error')
    return redirect(url_for('auth.login'))


def _resolve_user(claims):
    sub = claims.get('sub')
    if not sub:
        return None, _('The identity provider did not return a subject.')

    user = User.query.filter_by(oidc_sub=sub).first()
    if user:
        return user, None

    email = (claims.get('email') or '').strip()
    existing = User.query.filter(func.lower(User.email) == email.lower()).first() if email else None
    if existing:
        if claims.get('email_verified') is not True:
            return None, _('An account with this email exists, but the identity provider has not verified the address.')
        if existing.oidc_sub:
            return None, _('This account is already linked to a different single sign-on identity.')
        existing.oidc_sub = sub
        return existing, None

    if not current_app.config.get('OIDC_AUTO_CREATE', True):
        return None, _('No account is linked to this identity. Ask an administrator to create one.')
    if not email:
        return None, _('The identity provider did not return an email address.')

    user = User(username=_unique_username(claims, email), email=email, oidc_sub=sub)
    # SSO-only accounts get a password nobody knows, so the password form can never match.
    user.set_password(secrets.token_urlsafe(32))
    db.session.add(user)
    return user, None


def _unique_username(claims, email):
    base = claims.get('preferred_username') or email.split('@')[0]
    base = re.sub(r'[^A-Za-z0-9_.-]', '', base)[:56] or 'user'
    candidates = [base, *(f'{base}{n}' for n in range(2, 1000))]
    return next(c for c in candidates if not User.query.filter_by(username=c).first())


def _sync_admin(user, claims):
    group = current_app.config.get('OIDC_ADMIN_GROUP')
    if not group:
        return
    groups = claims.get(current_app.config.get('OIDC_GROUPS_CLAIM', 'groups')) or []
    if isinstance(groups, str):
        groups = [groups]
    user.is_admin = group in groups
