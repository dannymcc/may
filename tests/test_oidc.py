import pytest
import requests
from flask import g

from app import create_app, db
from app.models import User
from tests.conftest import TestConfig


class OIDCConfig(TestConfig):
    OIDC_ISSUER = 'https://idp.example.com'
    OIDC_CLIENT_ID = 'may'
    OIDC_CLIENT_SECRET = 'secret'
    OIDC_SCOPES = 'openid email profile'
    OIDC_PROVIDER_NAME = 'Authelia'
    OIDC_AUTO_CREATE = True
    OIDC_GROUPS_CLAIM = 'groups'
    OIDC_ADMIN_GROUP = ''
    OIDC_DISABLE_PASSWORD_LOGIN = False


def make_app(**overrides):
    config = type('Cfg', (OIDCConfig,), overrides)
    return create_app(config)


@pytest.fixture
def oidc_app():
    apps = []

    def build(**overrides):
        app = make_app(**overrides)
        ctx = app.app_context()
        ctx.push()
        apps.append(ctx)
        return app

    yield build
    db.session.remove()
    db.drop_all()
    for ctx in reversed(apps):
        ctx.pop()


def stub_provider(app, monkeypatch, claims, userinfo=None):
    """Stand in for the provider: one authorization round trip per login call.

    ``claims`` play the decoded ID token; ``userinfo``, when given, is what the
    UserInfo endpoint returns.
    """
    client = app.extensions['may_oidc'].provider
    states = iter(f'state-{n}' for n in range(1000))

    def create_authorization_url(uri):
        state = next(states)
        return {'url': f'https://idp.example.com/auth?redirect_uri={uri}&state={state}', 'state': state}

    metadata = {'userinfo_endpoint': 'https://idp.example.com/userinfo'} if userinfo is not None else {}
    monkeypatch.setattr(client, 'create_authorization_url', create_authorization_url)
    monkeypatch.setattr(client, 'save_authorize_data', lambda **kwargs: None)
    monkeypatch.setattr(client, 'load_server_metadata', lambda: metadata)
    monkeypatch.setattr(client, 'authorize_access_token', lambda: {'userinfo': claims})
    monkeypatch.setattr(client, 'userinfo', lambda token: dict(userinfo or {}))


def state_of(resp):
    return resp.location.rsplit('state=', 1)[1]


def sign_in(app, monkeypatch, claims, userinfo=None, client=None):
    stub_provider(app, monkeypatch, claims, userinfo)
    # The fixture keeps one app context alive, so Flask-Login's cached user in g
    # would otherwise leak from the previous sign-in into this one.
    g.pop('_login_user', None)
    client = client or app.test_client()
    state = state_of(client.get('/auth/oidc/login'))
    return client, client.get(f'/auth/oidc/callback?state={state}')


def test_disabled_without_config(client):
    assert client.get('/auth/oidc/login').status_code == 404
    assert b'Sign in with' not in client.get('/auth/login').data


def test_login_page_shows_provider_button(oidc_app):
    app = oidc_app()
    page = app.test_client().get('/auth/login').data
    assert b'Sign in with Authelia' in page
    assert b'name="password"' in page


def test_login_redirects_to_provider(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {})
    resp = app.test_client().get('/auth/oidc/login')
    assert resp.status_code == 302
    assert resp.location.startswith('https://idp.example.com/auth')
    assert 'oidc%2Fcallback' in resp.location or 'oidc/callback' in resp.location


def test_redirect_uri_override(oidc_app, monkeypatch):
    app = oidc_app(OIDC_REDIRECT_URI='https://may.home.lan/auth/oidc/callback')
    stub_provider(app, monkeypatch, {})
    resp = app.test_client().get('/auth/oidc/login')
    assert 'https://may.home.lan/auth/oidc/callback' in resp.location


def test_first_login_creates_user(oidc_app, monkeypatch):
    app = oidc_app()
    client, resp = sign_in(app, monkeypatch, {'sub': 'abc', 'email': 'jane@example.com', 'email_verified': True, 'preferred_username': 'jane'})
    assert resp.status_code == 302
    user = User.query.filter_by(oidc_sub='abc').one()
    assert (user.username, user.email, user.is_admin) == ('jane', 'jane@example.com', False)
    assert client.get('/auth/settings').status_code == 200


def test_returning_user_matched_on_sub_not_email(oidc_app, monkeypatch):
    app = oidc_app()
    sign_in(app, monkeypatch, {'sub': 'abc', 'email': 'jane@example.com', 'email_verified': True})
    sign_in(app, monkeypatch, {'sub': 'abc', 'email': 'changed@example.com', 'email_verified': True})
    assert User.query.filter_by(oidc_sub='abc').count() == 1


def test_links_existing_account_by_verified_email(oidc_app, monkeypatch):
    app = oidc_app(OIDC_LINK_BY_EMAIL=True)
    user = User(username='bob', email='Bob@example.com')
    user.set_password('x')
    db.session.add(user)
    db.session.commit()
    sign_in(app, monkeypatch, {'sub': 'bob-sub', 'email': 'bob@example.com', 'email_verified': True})
    assert db.session.get(User, user.id).oidc_sub == 'bob-sub'


def test_refuses_link_on_unverified_email(oidc_app, monkeypatch):
    app = oidc_app(OIDC_LINK_BY_EMAIL=True)
    user = User(username='bob', email='bob@example.com')
    user.set_password('x')
    db.session.add(user)
    db.session.commit()
    client, resp = sign_in(app, monkeypatch, {'sub': 'attacker', 'email': 'bob@example.com'})
    assert resp.location.endswith('/auth/login')
    assert db.session.get(User, user.id).oidc_sub is None
    assert client.get('/auth/settings').status_code == 302


def test_refuses_relink_of_already_linked_account(oidc_app, monkeypatch):
    app = oidc_app(OIDC_LINK_BY_EMAIL=True)
    sign_in(app, monkeypatch, {'sub': 'one', 'email': 'jane@example.com', 'email_verified': True})
    sign_in(app, monkeypatch, {'sub': 'two', 'email': 'jane@example.com', 'email_verified': True})
    assert User.query.filter_by(oidc_sub='two').first() is None


def test_auto_create_off_refuses_unknown(oidc_app, monkeypatch):
    app = oidc_app(OIDC_AUTO_CREATE=False)
    _, resp = sign_in(app, monkeypatch, {'sub': 'new', 'email': 'new@example.com', 'email_verified': True})
    assert resp.location.endswith('/auth/login')
    assert User.query.filter_by(email='new@example.com').first() is None


def test_username_collision_gets_suffix(oidc_app, monkeypatch):
    app = oidc_app()
    sign_in(app, monkeypatch, {'sub': 's1', 'email': 'a@example.com', 'preferred_username': 'admin', 'email_verified': True})
    assert User.query.filter_by(oidc_sub='s1').one().username == 'admin2'


def test_admin_group_grants_and_revokes(oidc_app, monkeypatch):
    app = oidc_app(OIDC_ADMIN_GROUP='may-admins')
    sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'groups': ['may-admins'], 'email_verified': True})
    assert User.query.filter_by(oidc_sub='s').one().is_admin
    sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'groups': [], 'email_verified': True})
    assert not User.query.filter_by(oidc_sub='s').one().is_admin


def test_next_is_honoured_and_open_redirect_blocked(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True})
    client = app.test_client()
    state = state_of(client.get('/auth/oidc/login?next=/vehicles/'))
    assert client.get(f'/auth/oidc/callback?state={state}').location.endswith('/vehicles/')
    client.get('/auth/logout')
    state = state_of(client.get('/auth/oidc/login?next=https://evil.example.com/'))
    assert 'evil' not in client.get(f'/auth/oidc/callback?state={state}').location


def test_next_is_kept_per_sign_in(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True})
    client = app.test_client()
    first = state_of(client.get('/auth/oidc/login?next=/vehicles/'))
    state_of(client.get('/auth/oidc/login?next=/fuel/'))
    assert client.get(f'/auth/oidc/callback?state={first}').location.endswith('/vehicles/')


def test_claims_from_userinfo_endpoint(oidc_app, monkeypatch):
    app = oidc_app(OIDC_ADMIN_GROUP='may-admins')
    sign_in(app, monkeypatch, {'sub': 's'},
            userinfo={'sub': 's', 'email': 'u@example.com', 'email_verified': True, 'groups': ['may-admins']})
    user = User.query.filter_by(oidc_sub='s').one()
    assert (user.email, user.is_admin) == ('u@example.com', True)


def test_userinfo_with_other_subject_is_refused(oidc_app, monkeypatch):
    app = oidc_app()
    _, resp = sign_in(app, monkeypatch, {'sub': 's'},
                      userinfo={'sub': 'other', 'email': 'u@example.com', 'email_verified': True})
    assert resp.location.endswith('/auth/login')
    assert User.query.filter_by(email='u@example.com').first() is None


def test_ambiguous_email_is_refused(oidc_app, monkeypatch):
    app = oidc_app(OIDC_LINK_BY_EMAIL=True)
    for name, email in (('bob1', 'Bob@example.com'), ('bob2', 'bob@example.com')):
        user = User(username=name, email=email)
        user.set_password('x')
        db.session.add(user)
    db.session.commit()
    _, resp = sign_in(app, monkeypatch, {'sub': 'b', 'email': 'BOB@example.com', 'email_verified': True})
    assert resp.location.endswith('/auth/login')
    assert User.query.filter_by(oidc_sub='b').first() is None


def test_auto_create_requires_verified_email(oidc_app, monkeypatch):
    app = oidc_app()
    _, resp = sign_in(app, monkeypatch, {'sub': 'n', 'email': 'n@example.com', 'email_verified': False})
    assert resp.location.endswith('/auth/login')
    assert User.query.filter_by(email='n@example.com').first() is None


def test_password_login_can_be_disabled(oidc_app):
    app = oidc_app(OIDC_DISABLE_PASSWORD_LOGIN=True)
    client = app.test_client()
    page = client.get('/auth/login').data
    assert b'name="password"' not in page
    assert client.post('/auth/login', data={'username': 'admin', 'password': 'admin'}).status_code == 403
    assert client.get('/auth/register').status_code == 302


def test_unreachable_provider_flashes_instead_of_500(oidc_app, monkeypatch):
    app = oidc_app()
    client_obj = app.extensions['may_oidc'].provider

    def boom(*args, **kwargs):
        raise requests.ConnectionError('idp down')

    monkeypatch.setattr(client_obj, 'create_authorization_url', boom)
    monkeypatch.setattr(client_obj, 'authorize_access_token', boom)
    client = app.test_client()
    assert client.get('/auth/oidc/login').location.endswith('/auth/login')
    assert client.get('/auth/oidc/callback').location.endswith('/auth/login')


def make_user(username, email, password='Sup3r-secret-pw', **kwargs):
    user = User(username=username, email=email, **kwargs)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def password_login(app, username, password='Sup3r-secret-pw'):
    g.pop('_login_user', None)
    client = app.test_client()
    resp = client.post('/auth/login', data={'username': username, 'password': password})
    assert resp.status_code == 302 and '/auth/login' not in resp.location
    return client


def test_email_match_is_not_linked_by_default(oidc_app, monkeypatch):
    app = oidc_app()
    user = make_user('bob', 'bob@example.com')
    client, resp = sign_in(app, monkeypatch, {'sub': 'bob-sub', 'email': 'bob@example.com', 'email_verified': True})
    assert resp.location.endswith('/auth/login')
    assert db.session.get(User, user.id).oidc_sub is None
    assert User.query.filter_by(oidc_sub='bob-sub').first() is None


def test_signed_in_user_links_from_settings(oidc_app, monkeypatch):
    app = oidc_app()
    user = make_user('bob', 'bob@example.com')
    client = password_login(app, 'bob')
    page = client.get('/auth/settings').data
    assert b'Link Authelia' in page

    stub_provider(app, monkeypatch, {'sub': 'bob-sub', 'email': 'other@example.com'})
    state = state_of(client.post('/auth/oidc/link'))
    resp = client.get(f'/auth/oidc/callback?state={state}')
    assert resp.location.endswith('/auth/settings')
    assert db.session.get(User, user.id).oidc_sub == 'bob-sub'
    assert b'Your account is linked to Authelia' in client.get('/auth/settings').data

    g.pop('_login_user', None)
    _, resp = sign_in(app, monkeypatch, {'sub': 'bob-sub'})
    assert '/auth/login' not in resp.location


def test_link_refuses_identity_owned_by_another_account(oidc_app, monkeypatch):
    app = oidc_app()
    make_user('alice', 'alice@example.com', oidc_sub='taken')
    bob = make_user('bob', 'bob@example.com')
    client = password_login(app, 'bob')
    stub_provider(app, monkeypatch, {'sub': 'taken'})
    state = state_of(client.post('/auth/oidc/link'))
    assert client.get(f'/auth/oidc/callback?state={state}').location.endswith('/auth/settings')
    assert db.session.get(User, bob.id).oidc_sub is None


def test_link_needs_a_signed_in_post(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's'})
    client = app.test_client()
    assert client.get('/auth/oidc/link').status_code == 405
    assert '/auth/login' in client.post('/auth/oidc/link').location


def test_link_intent_is_not_used_by_another_session(oidc_app, monkeypatch):
    app = oidc_app()
    bob = make_user('bob', 'bob@example.com')
    client = password_login(app, 'bob')
    stub_provider(app, monkeypatch, {'sub': 'x'})
    state = state_of(client.post('/auth/oidc/link'))
    client.get('/auth/logout')
    g.pop('_login_user', None)
    client.get(f'/auth/oidc/callback?state={state}')
    assert db.session.get(User, bob.id).oidc_sub is None


def test_viewer_can_link(oidc_app, monkeypatch):
    app = oidc_app()
    viewer = make_user('viv', 'viv@example.com', role='viewer')
    client = password_login(app, 'viv')
    stub_provider(app, monkeypatch, {'sub': 'viv-sub'})
    state = state_of(client.post('/auth/oidc/link'))
    client.get(f'/auth/oidc/callback?state={state}')
    assert db.session.get(User, viewer.id).oidc_sub == 'viv-sub'


def test_userinfo_email_change_drops_id_token_verification(oidc_app, monkeypatch):
    app = oidc_app()
    _, resp = sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True},
                      userinfo={'sub': 's', 'email': 'b@example.com'})
    assert resp.location.endswith('/auth/login')
    assert User.query.filter_by(email='b@example.com').first() is None


def test_userinfo_same_email_keeps_verification(oidc_app, monkeypatch):
    app = oidc_app()
    sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True},
            userinfo={'sub': 's', 'email': 'a@example.com', 'name': 'A'})
    assert User.query.filter_by(oidc_sub='s').one().email == 'a@example.com'


def test_pending_sign_ins_are_bounded(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True})
    client = app.test_client()
    states = [state_of(client.get('/auth/oidc/login')) for _ in range(25)]
    with client.session_transaction() as sess:
        assert [p['state'] for p in sess['oidc_pending']] == states[-10:]


def test_failed_callback_clears_its_pending_entry(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'nobody@example.com', 'email_verified': False})
    client = app.test_client()
    state = state_of(client.get('/auth/oidc/login'))
    client.get(f'/auth/oidc/callback?state={state}')
    with client.session_transaction() as sess:
        assert state not in [p['state'] for p in sess['oidc_pending']]


def test_pending_in_old_format_is_discarded(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'email_verified': True})
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['oidc_pending'] = {'old-state': {'next': None, 'link': None}}
    assert client.get('/auth/oidc/callback?state=old-state').location.endswith('/auth/login')
    with client.session_transaction() as sess:
        assert sess['oidc_pending'] == []


def test_token_without_id_token_is_refused(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {}, userinfo={'sub': 's', 'email': 'u@example.com', 'email_verified': True})
    provider = app.extensions['may_oidc'].provider
    monkeypatch.setattr(provider, 'authorize_access_token', lambda: {'access_token': 'at'})
    g.pop('_login_user', None)
    client = app.test_client()
    state = state_of(client.get('/auth/oidc/login'))
    assert client.get(f'/auth/oidc/callback?state={state}').location.endswith('/auth/login')
    assert User.query.filter_by(email='u@example.com').first() is None


def test_callback_without_its_intent_is_refused(oidc_app, monkeypatch):
    app = oidc_app()
    make_user('alice', 'alice@example.com', oidc_sub='alice-sub')
    bob = make_user('bob', 'bob@example.com')
    client = password_login(app, 'bob')
    stub_provider(app, monkeypatch, {'sub': 'alice-sub'})
    link_state = state_of(client.post('/auth/oidc/link'))
    for _ in range(10):
        client.post('/auth/oidc/link')
    resp = client.get(f'/auth/oidc/callback?state={link_state}')
    assert resp.location.endswith('/auth/login')
    g.pop('_login_user', None)
    assert b'bob' in client.get('/auth/settings').data
    assert db.session.get(User, bob.id).oidc_sub is None
