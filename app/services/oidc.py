"""OpenID Connect single sign-on (Authentik, Authelia, Keycloak, Pocket ID...).

A small authorization-code client with PKCE. It deliberately depends only on
``requests`` and ``PyJWT`` and knows nothing about Flask or the database, so
the protocol handling can be tested on its own; account lookup lives in
``app.services.oidc_accounts``.
"""
import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import urlencode

import jwt
import requests

DISCOVERY_TTL = 3600  # seconds
JWKS_TTL = 3600
CLOCK_SKEW = 60

ASYMMETRIC_ALGS = {'RS256', 'RS384', 'RS512', 'PS256', 'PS384', 'PS512',
                   'ES256', 'ES384', 'ES512', 'EdDSA'}
SYMMETRIC_ALGS = {'HS256', 'HS384', 'HS512'}


class OIDCError(Exception):
    """Anything that should stop a sign-in. The message is safe to log."""


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def pkce_pair():
    """A (verifier, S256 challenge) pair as defined by RFC 7636."""
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode('ascii')).digest())
    return verifier, challenge


class OIDCClient:
    def __init__(self, issuer, client_id, client_secret='', scopes='openid email profile',
                 timeout=10, http=None, verify_tls=True):
        if not issuer or not client_id:
            raise OIDCError('OIDC_ISSUER and OIDC_CLIENT_ID must both be set')
        self.issuer = issuer.strip()
        self.client_id = client_id
        self.client_secret = client_secret or ''
        scope_list = scopes.split() if scopes else []
        if 'openid' not in scope_list:
            scope_list.insert(0, 'openid')
        self.scopes = ' '.join(scope_list)
        self.timeout = timeout
        self.http = http or requests
        self.verify_tls = verify_tls
        self._lock = threading.Lock()
        self._metadata = None
        self._metadata_at = 0
        self._jwks = None
        self._jwks_at = 0

    # -- discovery ---------------------------------------------------------

    @property
    def discovery_url(self):
        return self.issuer.rstrip('/') + '/.well-known/openid-configuration'

    def _get_json(self, url, **kwargs):
        try:
            resp = self.http.get(url, timeout=self.timeout, verify=self.verify_tls, **kwargs)
        except requests.RequestException as e:
            raise OIDCError(f'Could not reach {url}: {e}') from e
        if resp.status_code != 200:
            raise OIDCError(f'{url} answered HTTP {resp.status_code}')
        try:
            return resp.json()
        except ValueError as e:
            raise OIDCError(f'{url} did not return JSON') from e

    def metadata(self, force=False):
        with self._lock:
            fresh = self._metadata and time.time() - self._metadata_at < DISCOVERY_TTL
            if fresh and not force:
                return self._metadata
        data = self._get_json(self.discovery_url)
        for key in ('issuer', 'authorization_endpoint', 'token_endpoint', 'jwks_uri'):
            if not data.get(key):
                raise OIDCError(f'Provider metadata is missing "{key}"')
        if data['issuer'].rstrip('/') != self.issuer.rstrip('/'):
            raise OIDCError(
                f'Issuer mismatch: configured {self.issuer!r}, provider says {data["issuer"]!r}'
            )
        with self._lock:
            self._metadata, self._metadata_at = data, time.time()
        return data

    def _jwk_set(self, force=False):
        with self._lock:
            fresh = self._jwks and time.time() - self._jwks_at < JWKS_TTL
            if fresh and not force:
                return self._jwks
        data = self._get_json(self.metadata()['jwks_uri'])
        try:
            jwks = jwt.PyJWKSet.from_dict(data)
        except jwt.PyJWTError as e:
            raise OIDCError(f'Provider JWKS is unusable: {e}') from e
        with self._lock:
            self._jwks, self._jwks_at = jwks, time.time()
        return jwks

    # -- the flow ----------------------------------------------------------

    def authorization_url(self, redirect_uri, **extra):
        """The URL to send the browser to, and the state to keep in the session."""
        meta = self.metadata()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = pkce_pair()
        params = {
            'response_type': 'code',
            'client_id': self.client_id,
            'redirect_uri': redirect_uri,
            'scope': self.scopes,
            'state': state,
            'nonce': nonce,
            'code_challenge': challenge,
            'code_challenge_method': 'S256',
        }
        params.update({k: v for k, v in extra.items() if v})
        sep = '&' if '?' in meta['authorization_endpoint'] else '?'
        url = meta['authorization_endpoint'] + sep + urlencode(params)
        return url, {'state': state, 'nonce': nonce, 'verifier': verifier,
                     'redirect_uri': redirect_uri}

    def exchange_code(self, code, redirect_uri, verifier):
        meta = self.metadata()
        data = {
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': redirect_uri,
            'code_verifier': verifier,
        }
        auth = None
        methods = meta.get('token_endpoint_auth_methods_supported') or ['client_secret_basic']
        if not self.client_secret:
            data['client_id'] = self.client_id  # public client
        elif 'client_secret_basic' in methods:
            auth = (self.client_id, self.client_secret)
        else:
            data['client_id'] = self.client_id
            data['client_secret'] = self.client_secret
        try:
            resp = self.http.post(meta['token_endpoint'], data=data, auth=auth,
                                  headers={'Accept': 'application/json'},
                                  timeout=self.timeout, verify=self.verify_tls)
        except requests.RequestException as e:
            raise OIDCError(f'Token request failed: {e}') from e
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code != 200:
            detail = body.get('error_description') or body.get('error') or f'HTTP {resp.status_code}'
            raise OIDCError(f'Token endpoint refused the code: {detail}')
        if not body.get('id_token'):
            raise OIDCError('Token response has no id_token (is the "openid" scope allowed?)')
        return body

    def validate_id_token(self, id_token, nonce):
        meta = self.metadata()
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as e:
            raise OIDCError(f'ID token is malformed: {e}') from e
        alg = header.get('alg')
        if alg in SYMMETRIC_ALGS:
            # Authentik signs with the client secret when the provider has no
            # signing key selected.
            if not self.client_secret:
                raise OIDCError('ID token is HMAC-signed but no client secret is configured')
            key = self.client_secret
        elif alg in ASYMMETRIC_ALGS:
            key = self._signing_key(header.get('kid'), alg)
        else:
            raise OIDCError(f'Unsupported ID token algorithm {alg!r}')
        try:
            claims = jwt.decode(
                id_token, key=key, algorithms=[alg], audience=self.client_id,
                issuer=meta['issuer'], leeway=CLOCK_SKEW,
                options={'require': ['iss', 'aud', 'exp', 'iat', 'sub']},
            )
        except jwt.PyJWTError as e:
            raise OIDCError(f'ID token rejected: {e}') from e
        aud = claims.get('aud')
        if isinstance(aud, list) and len(aud) > 1 and claims.get('azp') != self.client_id:
            raise OIDCError('ID token has several audiences and azp is not this client')
        if not nonce or not secrets.compare_digest(str(claims.get('nonce', '')), nonce):
            raise OIDCError('ID token nonce does not match this sign-in')
        return claims

    def _signing_key(self, kid, alg):
        for attempt in (False, True):  # retry once with a fresh JWKS (key rotation)
            jwks = self._jwk_set(force=attempt)
            candidates = [k for k in jwks.keys
                          if (kid is None or k.key_id == kid)
                          and getattr(k, 'public_key_use', None) in (None, 'sig')]
            if candidates:
                return candidates[0].key
        raise OIDCError(f'No signing key with kid {kid!r} in the provider JWKS')

    def userinfo(self, access_token):
        endpoint = self.metadata().get('userinfo_endpoint')
        if not endpoint or not access_token:
            return {}
        return self._get_json(endpoint, headers={'Authorization': f'Bearer {access_token}'})

    def logout_url(self, id_token_hint=None, post_logout_redirect_uri=None):
        try:
            endpoint = self.metadata().get('end_session_endpoint')
        except OIDCError:
            return None
        if not endpoint:
            return None
        params = {'client_id': self.client_id}
        if id_token_hint:
            params['id_token_hint'] = id_token_hint
        if post_logout_redirect_uri:
            params['post_logout_redirect_uri'] = post_logout_redirect_uri
        sep = '&' if '?' in endpoint else '?'
        return endpoint + sep + urlencode(params)

    def sign_in(self, code, redirect_uri, verifier, nonce):
        """Finish the flow: returns (claims, tokens). Userinfo claims are merged
        in where the ID token lacks them (Authentik leaves groups out of the ID
        token unless "Include claims in id_token" is ticked)."""
        tokens = self.exchange_code(code, redirect_uri, verifier)
        claims = self.validate_id_token(tokens['id_token'], nonce)
        try:
            info = self.userinfo(tokens.get('access_token'))
        except OIDCError:
            info = {}
        if info and info.get('sub') == claims['sub']:
            for key, value in info.items():
                claims.setdefault(key, value)
        return claims, tokens


_clients = {}
_clients_lock = threading.Lock()


def client_from_config(config):
    """A cached client for a Flask config mapping."""
    key = (config.get('OIDC_ISSUER'), config.get('OIDC_CLIENT_ID'),
           config.get('OIDC_CLIENT_SECRET'), config.get('OIDC_SCOPES'))
    with _clients_lock:
        client = _clients.get(key)
        if client is None:
            client = OIDCClient(
                issuer=config.get('OIDC_ISSUER'),
                client_id=config.get('OIDC_CLIENT_ID'),
                client_secret=config.get('OIDC_CLIENT_SECRET'),
                scopes=config.get('OIDC_SCOPES') or 'openid email profile',
                verify_tls=config.get('OIDC_VERIFY_TLS', True),
            )
            _clients[key] = client
        return client


def claim_groups(claims, claim_name='groups'):
    """Group names from a claim that may be a list, a string or missing."""
    value = claims.get(claim_name)
    if isinstance(value, str):
        return {g.strip() for g in value.replace(',', ' ').split() if g.strip()}
    if isinstance(value, (list, tuple, set)):
        return {str(g) for g in value}
    return set()
