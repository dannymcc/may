"""Signing out, or changing a password, must end the session on the server.

The cookies used to carry only a signed user id, so a copy kept working after
logout, after a password change and across restarts.

These tests build their own app on a database file and keep no app context
open, so every request loads its user from its cookies as it does in production.
"""
from datetime import timedelta

import pytest
from flask_login import encode_cookie
from sqlalchemy import inspect, text

from app import create_app, db
from app.models import User
from tests.conftest import TestConfig
from tests.test_oidc import OIDCConfig, state_of, stub_provider

PASSWORD = 'TestPass123!'
NEW_PASSWORD = 'Changed456!'
COOKIES = ('session', 'remember_token')


@pytest.fixture
def build_app(tmp_path):
    """Build apps sharing one database file, as a restart or second worker would."""
    apps = []

    def build(base=TestConfig):
        config = type('Cfg', (base,), {
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path / "may.db"}',
            'UPLOAD_FOLDER': str(tmp_path / 'uploads'),
        })
        apps.append(create_app(config))
        return apps[-1]

    yield build
    for app in apps:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


@pytest.fixture
def site(build_app):
    app = build_app()
    add_user(app, 'driver')
    add_user(app, 'boss', is_admin=True)
    return app


def add_user(app, username, **kwargs):
    with app.app_context():
        user = User(username=username, email=f'{username}@example.com', **kwargs)
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
        return user.id


def user_id(app, username):
    with app.app_context():
        return User.query.filter_by(username=username).one().id


def sign_in(app, username='driver', password=PASSWORD, remember=True):
    client = app.test_client()
    data = {'username': username, 'password': password}
    if remember:
        data['remember'] = 'on'
    response = client.post('/auth/login', data=data)
    assert response.status_code == 302
    assert signed_in(client)
    return client


def signed_in(client):
    return client.get('/auth/settings').status_code == 200


def copy_cookies(client):
    return {name: client.get_cookie(name).value for name in COOKIES if client.get_cookie(name)}


def replay(app, cookies):
    client = app.test_client()
    for name, value in cookies.items():
        client.set_cookie(name, value)
    return client


def assert_revoked(app, cookies):
    """Neither cookie works, separately or together, for reads or writes."""
    assert set(cookies) == set(COOKIES)
    for subset in (cookies, *({name: value} for name, value in cookies.items())):
        assert not signed_in(replay(app, subset)), sorted(subset)
        response = replay(app, subset).post('/auth/menu-preferences', data={'start_page': 'fuel'})
        assert response.status_code == 302 and '/auth/login' in response.location, sorted(subset)


def test_each_cookie_signs_in_until_logout(site):
    client = sign_in(site)
    cookies = copy_cookies(client)
    for name in COOKIES:
        assert signed_in(replay(site, {name: cookies[name]})), name

    client.get('/auth/logout')

    assert not signed_in(client)
    assert_revoked(site, cookies)


def test_logout_from_a_remembered_browser_revokes_its_cookies(site):
    cookies = copy_cookies(sign_in(site))
    replay(site, {'remember_token': cookies['remember_token']}).get('/auth/logout')
    assert_revoked(site, cookies)


def test_logout_holds_after_a_restart_and_in_other_workers(site, build_app):
    worker = build_app()
    client = sign_in(site)
    cookies = copy_cookies(client)
    assert signed_in(replay(worker, cookies))

    client.get('/auth/logout')

    assert_revoked(worker, cookies)
    assert_revoked(build_app(), cookies)


def test_logout_leaves_other_devices_signed_in(site):
    phone, laptop = sign_in(site), sign_in(site)
    phone.get('/auth/logout')
    assert not signed_in(phone)
    assert signed_in(laptop)


def test_changing_own_password_ends_every_other_session(site):
    browser, other = sign_in(site), sign_in(site)
    before, elsewhere = copy_cookies(browser), copy_cookies(other)

    response = browser.post('/auth/settings', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': NEW_PASSWORD})
    assert response.location.endswith('/auth/settings')

    assert_revoked(site, before)
    assert_revoked(site, elsewhere)
    # This browser carries on, and is still remembered.
    assert signed_in(browser)
    assert signed_in(replay(site, {'remember_token': copy_cookies(browser)['remember_token']}))
    sign_in(site, password=NEW_PASSWORD)


def test_password_change_does_not_start_remembering_a_browser(site):
    browser = sign_in(site, remember=False)
    browser.post('/auth/settings', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': NEW_PASSWORD})
    assert signed_in(browser)
    assert browser.get_cookie('remember_token') is None


def test_rejected_password_change_ends_nothing(site):
    browser, other = sign_in(site), sign_in(site)
    browser.post('/auth/settings', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': 'Different789!'})
    assert signed_in(browser) and signed_in(other)


def test_emailed_reset_ends_every_session(site):
    cookies = copy_cookies(sign_in(site))
    with site.app_context():
        token = User.query.filter_by(username='driver').one().generate_reset_token()
        db.session.commit()
    response = site.test_client().post(f'/auth/reset-password/{token}', data={
        'password': NEW_PASSWORD, 'confirm_password': NEW_PASSWORD})
    assert response.location.endswith('/auth/login')
    assert_revoked(site, cookies)


def test_admin_reset_ends_only_that_users_sessions(site):
    admin = sign_in(site, 'boss')
    cookies = copy_cookies(sign_in(site))
    admin.post(f'/auth/users/{user_id(site, "driver")}/edit', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': NEW_PASSWORD})
    assert_revoked(site, cookies)
    assert signed_in(admin)


def test_admin_editing_their_own_password_stays_signed_in(site):
    admin = sign_in(site, 'boss')
    before = copy_cookies(admin)
    admin.post(f'/auth/users/{user_id(site, "boss")}/edit', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': NEW_PASSWORD})
    assert_revoked(site, before)
    assert signed_in(admin)


def test_deleted_accounts_cookie_never_opens_a_later_account(site):
    old_id = add_user(site, 'leaver')
    cookies = copy_cookies(sign_in(site, 'leaver'))
    sign_in(site, 'boss').post(f'/auth/users/{old_id}/delete')
    assert add_user(site, 'joiner') == old_id  # SQLite hands the id out again
    assert_revoked(site, cookies)


@pytest.mark.parametrize('value', ['id', 'not-a-number', ''])
def test_old_or_malformed_cookies_are_signed_out(site, value):
    if value == 'id':
        value = str(user_id(site, 'driver'))
    client = site.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = value
        session['_fresh'] = True
    signed = {'session': client.get_cookie('session').value,
              'remember_token': encode_cookie(value, key=site.config['SECRET_KEY'])}
    assert_revoked(site, signed)
    assert_revoked(site, {'session': 'garbage', 'remember_token': 'garbage|garbage'})


def test_oidc_sign_in_can_be_revoked(build_app, monkeypatch):
    app = build_app(OIDCConfig)
    stub_provider(app, monkeypatch, {'sub': 's', 'email': 'sso@example.com', 'email_verified': True})
    client = app.test_client()
    state = state_of(client.get('/auth/oidc/login'))
    client.get(f'/auth/oidc/callback?state={state}')
    assert signed_in(client)
    cookies = copy_cookies(client)

    client.get('/auth/logout')

    assert not signed_in(replay(app, cookies))


def test_api_key_survives_logout_and_password_change(site):
    with site.app_context():
        key = User.query.filter_by(username='driver').one().generate_api_key()
        db.session.commit()
    client = sign_in(site)
    client.post('/auth/settings', data={
        'new_password': NEW_PASSWORD, 'confirm_new_password': NEW_PASSWORD})
    client.get('/auth/logout')
    response = site.test_client().get('/api/v1/vehicles', headers={'X-API-Key': key})
    assert response.status_code == 200


def test_existing_database_gains_the_table_on_startup(site, build_app):
    with site.app_context():
        with db.engine.begin() as conn:
            conn.execute(text('DROP TABLE IF EXISTS user_sessions'))
    upgraded = build_app()
    with upgraded.app_context():
        assert 'user_sessions' in inspect(db.engine).get_table_names()
    sign_in(upgraded)


def test_expired_sessions_are_refused_and_pruned(site):
    from app.models import UserSession
    from app.services.user_sessions import SESSION_LIFETIME
    from app.utils import utcnow

    cookies = copy_cookies(sign_in(site))
    with site.app_context():
        UserSession.query.update({'created_at': utcnow() - SESSION_LIFETIME - timedelta(days=1)})
        db.session.commit()
    assert_revoked(site, cookies)

    sign_in(site)
    with site.app_context():
        assert UserSession.query.count() == 1
