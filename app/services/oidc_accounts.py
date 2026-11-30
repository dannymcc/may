"""Map a verified OIDC identity onto a May user account.

Order of matching, so existing May data stays attached to the same person:

1. an account already linked to this ``sub`` (the provider's stable user id);
2. an account with the same email address, when the provider vouches for the
   address (``email_verified``) or ``OIDC_TRUST_EMAIL`` is on;
3. optionally, an account with the same username (``OIDC_LINK_BY_USERNAME``);
4. otherwise a new account, if ``OIDC_AUTO_CREATE`` allows it.
"""
import logging
import re
import secrets

from sqlalchemy import func

from app import db
from app.models import User, USER_ROLES, ROLE_EDITOR

ROLE_NAMES = {code for code, _label in USER_ROLES}
from app.services.oidc import claim_groups

logger = logging.getLogger(__name__)


class OIDCAccountError(Exception):
    """A sign-in that verified fine but cannot be matched to an account.
    The message is shown to the user."""


def _clean_username(raw):
    name = re.sub(r'[^A-Za-z0-9_.-]', '', (raw or '').strip())[:60]
    return name or 'user'


def _unique_username(base):
    base = _clean_username(base)
    candidate, n = base, 1
    while User.query.filter(func.lower(User.username) == candidate.lower()).first():
        n += 1
        candidate = f'{base[:60]}{n}'
    return candidate


def _sync_admin(user, groups, config):
    admin_group = (config.get('OIDC_ADMIN_GROUP') or '').strip()
    if not admin_group:
        return
    should_be_admin = admin_group in groups
    if should_be_admin and not user.is_admin:
        user.is_admin = True
        logger.info('OIDC: %s promoted to admin via group %s', user.username, admin_group)
    elif not should_be_admin and user.is_admin:
        others = User.query.filter(User.is_admin.is_(True), User.id != user.id).count()
        if others == 0:
            logger.warning('OIDC: %s is not in %s but is the last admin; leaving admin on',
                           user.username, admin_group)
            return
        user.is_admin = False
        logger.info('OIDC: %s is no longer in %s; admin removed', user.username, admin_group)


def _role_from_groups(groups, config):
    """OIDC_ROLE_GROUPS="may-viewers=viewer,may-family=contributor" -> role."""
    mapping = config.get('OIDC_ROLE_GROUPS') or ''
    for pair in mapping.split(','):
        if '=' not in pair:
            continue
        group, role = (p.strip() for p in pair.split('=', 1))
        if group in groups and role in ROLE_NAMES:
            return role
    return None


def find_or_create_user(claims, config):
    sub = str(claims.get('sub') or '')
    if not sub:
        raise OIDCAccountError('The identity provider did not send a user id.')
    email = (claims.get('email') or '').strip()
    groups = claim_groups(claims, config.get('OIDC_GROUPS_CLAIM') or 'groups')

    required_group = (config.get('OIDC_REQUIRED_GROUP') or '').strip()
    if required_group and required_group not in groups:
        raise OIDCAccountError('Your account is not allowed to use this app.')

    user = User.query.filter_by(oidc_sub=sub).first()
    created = False

    if user is None and email:
        verified = claims.get('email_verified') is True or config.get('OIDC_TRUST_EMAIL')
        match = User.query.filter(func.lower(User.email) == email.lower()).first()
        if match is not None:
            if not verified:
                raise OIDCAccountError(
                    'An account with this email already exists, but the identity provider '
                    'did not mark the email as verified. Ask an admin to set OIDC_TRUST_EMAIL.')
            if match.oidc_sub and match.oidc_sub != sub:
                raise OIDCAccountError('This account is already linked to a different sign-in.')
            user = match

    if user is None and config.get('OIDC_LINK_BY_USERNAME'):
        name = claims.get('preferred_username')
        if name:
            match = User.query.filter(func.lower(User.username) == name.lower()).first()
            if match is not None and not match.oidc_sub:
                user = match

    if user is None:
        if not config.get('OIDC_AUTO_CREATE', True):
            raise OIDCAccountError('No account is linked to this sign-in. Ask an admin to create one.')
        if not email:
            raise OIDCAccountError('The identity provider did not send an email address '
                                   '(is the "email" scope enabled?).')
        role = _role_from_groups(groups, config) or config.get('OIDC_DEFAULT_ROLE') or ROLE_EDITOR
        if role not in ROLE_NAMES:
            role = ROLE_EDITOR
        user = User(
            username=_unique_username(claims.get('preferred_username') or email.split('@')[0]),
            email=email,
            role=role,
        )
        # Password sign-in stays possible later via "forgot password" / an admin
        # reset, but nobody knows this one.
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        created = True
    elif config.get('OIDC_ROLE_GROUPS'):
        role = _role_from_groups(groups, config)
        if role and role != user.role:
            user.role = role

    if user.oidc_sub != sub:
        user.oidc_sub = sub
        logger.info('OIDC: linked %s to subject %s', user.username or email, sub)

    _sync_admin(user, groups, config)
    db.session.commit()
    return user, created
