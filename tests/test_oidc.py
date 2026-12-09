import pytest
import requests
from flask import redirect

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


def stub_provider(app, monkeypatch, claims):
    client = app.extensions['may_oidc'].provider
    monkeypatch.setattr(client, 'authorize_redirect', lambda uri: redirect(f'https://idp.example.com/auth?redirect_uri={uri}'))
    monkeypatch.setattr(client, 'authorize_access_token', lambda: {'userinfo': claims})


def sign_in(app, monkeypatch, claims):
    stub_provider(app, monkeypatch, claims)
    client = app.test_client()
    client.get('/auth/oidc/login')
    return client, client.get('/auth/oidc/callback')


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
    app = oidc_app()
    user = User(username='bob', email='Bob@example.com')
    user.set_password('x')
    db.session.add(user)
    db.session.commit()
    sign_in(app, monkeypatch, {'sub': 'bob-sub', 'email': 'bob@example.com', 'email_verified': True})
    assert db.session.get(User, user.id).oidc_sub == 'bob-sub'


def test_refuses_link_on_unverified_email(oidc_app, monkeypatch):
    app = oidc_app()
    user = User(username='bob', email='bob@example.com')
    user.set_password('x')
    db.session.add(user)
    db.session.commit()
    client, resp = sign_in(app, monkeypatch, {'sub': 'attacker', 'email': 'bob@example.com'})
    assert resp.location.endswith('/auth/login')
    assert db.session.get(User, user.id).oidc_sub is None
    assert client.get('/auth/settings').status_code == 302


def test_refuses_relink_of_already_linked_account(oidc_app, monkeypatch):
    app = oidc_app()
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
    sign_in(app, monkeypatch, {'sub': 's1', 'email': 'a@example.com', 'preferred_username': 'admin'})
    assert User.query.filter_by(oidc_sub='s1').one().username == 'admin2'


def test_admin_group_grants_and_revokes(oidc_app, monkeypatch):
    app = oidc_app(OIDC_ADMIN_GROUP='may-admins')
    sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'groups': ['may-admins']})
    assert User.query.filter_by(oidc_sub='s').one().is_admin
    sign_in(app, monkeypatch, {'sub': 's', 'email': 'a@example.com', 'groups': []})
    assert not User.query.filter_by(oidc_sub='s').one().is_admin


def test_next_is_honoured_and_open_redirect_blocked(oidc_app, monkeypatch):
    app = oidc_app()
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'a@example.com'})
    client = app.test_client()
    client.get('/auth/oidc/login?next=/vehicles/')
    assert client.get('/auth/oidc/callback').location.endswith('/vehicles/')
    client.get('/auth/logout')
    client.get('/auth/oidc/login?next=https://evil.example.com/')
    assert 'evil' not in client.get('/auth/oidc/callback').location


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

    monkeypatch.setattr(client_obj, 'authorize_redirect', boom)
    monkeypatch.setattr(client_obj, 'authorize_access_token', boom)
    client = app.test_client()
    assert client.get('/auth/oidc/login').location.endswith('/auth/login')
    assert client.get('/auth/oidc/callback').location.endswith('/auth/login')
