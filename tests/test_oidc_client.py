"""Protocol tests for app.services.oidc. No Flask or database needed."""
import base64
import hashlib
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest

from app.services.oidc import OIDCClient, OIDCError, claim_groups, pkce_pair
from tests.oidc_fake import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeProvider

REDIRECT = 'https://may.example.test/auth/oidc/callback'


@pytest.fixture
def idp():
    return FakeProvider()


@pytest.fixture
def client(idp):
    return OIDCClient(ISSUER, CLIENT_ID, CLIENT_SECRET, http=idp)


def _full_flow(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, returned_state = idp.authorize(url)
    assert returned_state == state['state']
    return client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_pkce_challenge_matches_verifier():
    verifier, challenge = pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    assert challenge == expected and 43 <= len(verifier) <= 128


def test_authorization_url_carries_pkce_state_and_nonce(client):
    url, state = client.authorization_url(REDIRECT)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert q['response_type'] == 'code'
    assert q['client_id'] == CLIENT_ID
    assert q['redirect_uri'] == REDIRECT
    assert q['code_challenge_method'] == 'S256'
    assert q['state'] == state['state'] and q['nonce'] == state['nonce']
    assert 'openid' in q['scope'].split()


def test_full_sign_in_merges_userinfo_groups(client, idp):
    claims, tokens = _full_flow(client, idp)
    assert claims['sub'] == 'abc123'
    assert claims['email'] == 'driver@example.com'
    assert claim_groups(claims) == {'may-users'}
    post = [c for c in idp.calls if c[0] == 'POST'][0]
    assert post[2]['code_verifier']
    assert post[3] == (CLIENT_ID, CLIENT_SECRET)  # client_secret_basic


def test_wrong_nonce_is_rejected(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    with pytest.raises(OIDCError, match='nonce'):
        client.sign_in(code, REDIRECT, state['verifier'], 'not-the-nonce')


def test_wrong_audience_is_rejected(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    idp.override_id_token = idp.id_token(state['nonce'], aud='someone-else')
    with pytest.raises(OIDCError, match='rejected'):
        client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_expired_token_is_rejected(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    old = int(time.time()) - 3600
    idp.override_id_token = idp.id_token(state['nonce'], iat=old, exp=old + 60)
    with pytest.raises(OIDCError, match='rejected'):
        client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_token_signed_by_another_key_is_rejected(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    forger = FakeProvider()  # same kid, different key
    idp.override_id_token = forger.id_token(state['nonce'])
    with pytest.raises(OIDCError, match='rejected'):
        client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_unsigned_token_is_rejected(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    idp.override_id_token = jwt.encode({'sub': 'x', 'nonce': state['nonce']}, None, algorithm='none')
    with pytest.raises(OIDCError, match='Unsupported'):
        client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_hs256_signed_with_client_secret_is_accepted(client, idp):
    """Authentik providers without a signing key sign with the client secret."""
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    now = int(time.time())
    idp.override_id_token = jwt.encode(
        {'iss': ISSUER, 'aud': CLIENT_ID, 'iat': now, 'exp': now + 300, 'sub': 'abc123',
         'nonce': state['nonce']}, CLIENT_SECRET, algorithm='HS256')
    claims, _ = client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])
    assert claims['sub'] == 'abc123'


def test_issuer_mismatch_in_discovery_fails(idp):
    c = OIDCClient('https://auth.example.test/application/o/other/', CLIENT_ID, CLIENT_SECRET, http=idp)
    with pytest.raises(OIDCError):
        c.authorization_url(REDIRECT)


def test_token_endpoint_error_is_reported(client, idp):
    url, state = client.authorization_url(REDIRECT)
    code, _ = idp.authorize(url)
    idp.token_status = 400
    with pytest.raises(OIDCError, match='invalid_grant'):
        client.sign_in(code, REDIRECT, state['verifier'], state['nonce'])


def test_logout_url(client):
    url = client.logout_url('tok', 'https://may.example.test/auth/login?local=1')
    q = parse_qs(urlparse(url).query)
    assert url.startswith(ISSUER + 'end-session/')
    assert q['id_token_hint'] == ['tok']


def test_claim_groups_shapes():
    assert claim_groups({'groups': 'a, b c'}) == {'a', 'b', 'c'}
    assert claim_groups({'groups': ['a']}) == {'a'}
    assert claim_groups({}) == set()
