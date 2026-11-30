"""A stand-in OpenID provider for tests: signs real RS256 ID tokens."""
import json
import time
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = 'https://auth.example.test/application/o/may/'
CLIENT_ID = 'may-client'
CLIENT_SECRET = 'may-test-client-secret-0123456789abcdefghij'


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError('not json')


class FakeProvider:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = 'k1'
        self.claims = {'sub': 'abc123', 'email': 'driver@example.com', 'email_verified': True,
                       'preferred_username': 'driver', 'name': 'Driver'}
        self.userinfo_extra = {'groups': ['may-users']}
        self.codes = {}
        self.token_status = 200
        self.calls = []
        self.override_id_token = None

    # -- what the client fetches -----------------------------------------
    def metadata(self):
        return {
            'issuer': ISSUER,
            'authorization_endpoint': 'https://auth.example.test/application/o/authorize/',
            'token_endpoint': 'https://auth.example.test/application/o/token/',
            'userinfo_endpoint': 'https://auth.example.test/application/o/userinfo/',
            'end_session_endpoint': ISSUER + 'end-session/',
            'jwks_uri': ISSUER + 'jwks/',
            'token_endpoint_auth_methods_supported': ['client_secret_post', 'client_secret_basic'],
            'id_token_signing_alg_values_supported': ['RS256'],
        }

    def jwks(self):
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update({'kid': self.kid, 'use': 'sig', 'alg': 'RS256'})
        return {'keys': [jwk]}

    def id_token(self, nonce, **overrides):
        now = int(time.time())
        payload = {'iss': ISSUER, 'aud': CLIENT_ID, 'iat': now, 'exp': now + 300,
                   'nonce': nonce, **self.claims}
        payload.update(overrides)
        return jwt.encode(payload, self.key, algorithm='RS256', headers={'kid': self.kid})

    def authorize(self, url):
        """Pretend the user signed in; returns (code, state) for the callback."""
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        code = f'code-{len(self.codes)}'
        self.codes[code] = q
        return code, q['state']

    # -- the requests-like interface ---------------------------------------
    def get(self, url, timeout=None, verify=True, headers=None):
        self.calls.append(('GET', url))
        if url == ISSUER.rstrip('/') + '/.well-known/openid-configuration':
            return FakeResponse(200, self.metadata())
        if url == self.metadata()['jwks_uri']:
            return FakeResponse(200, self.jwks())
        if url == self.metadata()['userinfo_endpoint']:
            return FakeResponse(200, {'sub': self.claims['sub'], **self.userinfo_extra})
        return FakeResponse(404, {})

    def post(self, url, data=None, auth=None, headers=None, timeout=None, verify=True):
        self.calls.append(('POST', url, dict(data or {}), auth))
        if self.token_status != 200:
            return FakeResponse(self.token_status, {'error': 'invalid_grant'})
        req = self.codes.get(data.get('code'))
        if not req or req['redirect_uri'] != data.get('redirect_uri'):
            return FakeResponse(400, {'error': 'invalid_grant'})
        token = self.override_id_token or self.id_token(req['nonce'])
        return FakeResponse(200, {'access_token': 'at', 'token_type': 'Bearer', 'id_token': token})
