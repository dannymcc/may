"""End-to-end SSO sign-in through the Flask routes, against a fake provider."""
from urllib.parse import parse_qs, urlparse

import pytest

from app import db
from app.models import User
from app.services import oidc as oidc_module
from app.services.oidc import OIDCClient
from tests.oidc_fake import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeProvider


@pytest.fixture
def idp(app, monkeypatch):
    provider = FakeProvider()
    client = OIDCClient(ISSUER, CLIENT_ID, CLIENT_SECRET, http=provider)
    monkeypatch.setattr(oidc_module, 'client_from_config', lambda config: client)
    app.config.update(OIDC_ENABLED=True, OIDC_ISSUER=ISSUER, OIDC_CLIENT_ID=CLIENT_ID,
                      OIDC_CLIENT_SECRET=CLIENT_SECRET, OIDC_PROVIDER_NAME='Authentik',
                      OIDC_AUTO_CREATE=True, OIDC_TRUST_EMAIL=False, OIDC_ADMIN_GROUP='',
                      OIDC_REQUIRED_GROUP='', OIDC_ROLE_GROUPS='', OIDC_AUTO_REDIRECT=False,
                      OIDC_DISABLE_PASSWORD_LOGIN=False, OIDC_LOGOUT_FROM_PROVIDER=True,
                      OIDC_DEFAULT_ROLE='editor', OIDC_GROUPS_CLAIM='groups',
                      OIDC_LINK_BY_USERNAME=False, OIDC_REDIRECT_URI='', OIDC_REMEMBER_ME=True)
    return provider


def _sign_in(client, idp, next_url=None):
    resp = client.get('/auth/oidc/login' + (f'?next={next_url}' if next_url else ''))
    assert resp.status_code == 302
    code, state = idp.authorize(resp.headers['Location'])
    return client.get(f'/auth/oidc/callback?code={code}&state={state}')


def test_login_page_shows_sso_button(client, idp):
    resp = client.get('/auth/login')
    assert b'Sign in with Authentik' in resp.data
    assert b'name="password"' in resp.data


def test_sso_hidden_when_disabled(client, app):
    app.config['OIDC_ENABLED'] = False
    assert b'data-oidc-login' not in client.get('/auth/login').data
    assert client.get('/auth/oidc/login').status_code == 404


def test_new_user_is_created_and_signed_in(client, idp):
    resp = _sign_in(client, idp)
    assert resp.status_code == 302
    user = User.query.filter_by(oidc_sub='abc123').one()
    assert user.email == 'driver@example.com'
    assert user.username == 'driver'
    assert user.role == 'editor'
    assert client.get('/auth/settings').status_code == 200


def test_existing_account_is_linked_by_verified_email(client, idp, test_user):
    idp.claims['email'] = 'TEST@example.com'
    _sign_in(client, idp)
    db.session.refresh(test_user)
    assert test_user.oidc_sub == 'abc123'
    assert User.query.filter_by(email='driver@example.com').count() == 0


def test_unverified_email_does_not_take_over_account(client, idp, test_user):
    idp.claims.update(email='test@example.com', email_verified=False)
    resp = _sign_in(client, idp)
    assert resp.status_code == 302
    db.session.refresh(test_user)
    assert test_user.oidc_sub is None
    assert client.get('/auth/settings').status_code == 302  # not signed in


def test_second_sign_in_uses_the_link_even_if_email_changes(client, idp, test_user):
    idp.claims['email'] = 'test@example.com'
    _sign_in(client, idp)
    client.get('/auth/logout')
    idp.claims['email'] = 'new-address@example.com'
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').one().id == test_user.id


def test_state_mismatch_is_refused(client, idp):
    resp = client.get('/auth/oidc/login')
    code, _ = idp.authorize(resp.headers['Location'])
    resp = client.get(f'/auth/oidc/callback?code={code}&state=forged')
    assert resp.status_code == 302
    assert User.query.filter_by(oidc_sub='abc123').count() == 0


def test_required_group_blocks_outsiders(client, app, idp):
    app.config['OIDC_REQUIRED_GROUP'] = 'may-admins-only'
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').count() == 0


def test_admin_group_promotes(client, app, idp):
    app.config['OIDC_ADMIN_GROUP'] = 'may-users'
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').one().is_admin is True


def test_role_groups_map_to_role(client, app, idp):
    app.config['OIDC_ROLE_GROUPS'] = 'may-users=contributor'
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').one().role == 'contributor'


def test_auto_create_off_refuses_unknown_people(client, app, idp):
    app.config['OIDC_AUTO_CREATE'] = False
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').count() == 0


def test_username_clash_gets_a_suffix(client, idp, test_user):
    idp.claims.update(preferred_username='testuser', email='someone-else@example.com')
    _sign_in(client, idp)
    assert User.query.filter_by(oidc_sub='abc123').one().username == 'testuser2'


def test_next_url_is_honoured(client, idp):
    resp = _sign_in(client, idp, next_url='/vehicles/')
    assert resp.headers['Location'].endswith('/vehicles/')


def test_password_login_can_be_disabled(client, app, idp, test_user):
    app.config['OIDC_DISABLE_PASSWORD_LOGIN'] = True
    assert b'name="password"' not in client.get('/auth/login').data
    client.post('/auth/login', data={'username': 'testuser', 'password': 'TestPass123!'})
    assert client.get('/auth/settings').status_code == 302


def test_auto_redirect_and_local_escape_hatch(client, app, idp):
    app.config['OIDC_AUTO_REDIRECT'] = True
    resp = client.get('/auth/login')
    assert resp.status_code == 302 and '/auth/oidc/login' in resp.headers['Location']
    assert client.get('/auth/login?local=1').status_code == 200


def test_logout_goes_through_provider(client, idp):
    _sign_in(client, idp)
    resp = client.get('/auth/logout')
    assert resp.status_code == 302
    loc = resp.headers['Location']
    assert loc.startswith(ISSUER + 'end-session/')
    assert 'local=1' in parse_qs(urlparse(loc).query)['post_logout_redirect_uri'][0]


def test_quick_fuel_fab_shown_on_pages(auth_client, sample_vehicle):
    resp = auth_client.get(f'/vehicles/{sample_vehicle.id}')
    assert b'data-quick-fuel-fab' in resp.data
    assert f'/fuel/quick?vehicle_id={sample_vehicle.id}'.encode() in resp.data
    assert b'data-vehicle-quick-fuel' in resp.data


def test_quick_fuel_fab_can_be_switched_off(auth_client, test_user):
    test_user.show_quick_fab = False
    db.session.commit()
    assert b'data-quick-fuel-fab' not in auth_client.get('/').data
