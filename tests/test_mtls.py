"""Exercise the supplied proxy configuration with real certificate verification."""
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


def openssl(directory, *args):
    subprocess.run(['openssl', *args], cwd=directory, check=True, capture_output=True)


@pytest.fixture(scope='module')
def pki(tmp_path_factory):
    path = tmp_path_factory.mktemp('mtls-pki')
    for name in ('server-ca', 'client-ca', 'other-ca'):
        openssl(path, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
                '-subj', f'/CN={name}', '-keyout', f'{name}.key', '-out', f'{name}.pem',
                '-addext', 'basicConstraints=critical,CA:TRUE',
                '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
    for name, ca, purpose in [('server', 'server-ca', 'serverAuth'), ('client', 'client-ca', 'clientAuth'),
                              ('untrusted', 'other-ca', 'clientAuth'), ('wrong-purpose', 'client-ca', 'serverAuth')]:
        openssl(path, 'req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', f'/CN={name}',
                '-keyout', f'{name}.key', '-out', f'{name}.csr')
        (path / f'{name}.ext').write_text(
            f'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage={purpose}\n'
            + ('subjectAltName=DNS:localhost,IP:127.0.0.1\n' if name == 'server' else ''))
        openssl(path, 'x509', '-req', '-in', f'{name}.csr', '-CA', f'{ca}.pem', '-CAkey', f'{ca}.key',
                '-CAcreateserial', '-days', '1', '-out', f'{name}.pem', '-extfile', f'{name}.ext')
    return path


def test_mtls_gate_with_real_may(app, test_user, pki, tmp_path):
    caddy = os.environ.get('MAY_TEST_CADDY') or shutil.which('caddy')
    if not caddy and os.environ.get('GITHUB_ACTIONS') == 'true':
        # GitHub's standard runner already provides Docker. Keep this optional
        # integration dependency local to its test instead of altering CI jobs.
        assert shutil.which('docker'), 'GitHub mTLS checks require Docker'
        executable = tmp_path / 'caddy'
        with executable.open('wb') as binary:
            subprocess.run(['docker', 'run', '--rm', '--entrypoint', 'cat',
                            'caddy:2-alpine', '/usr/bin/caddy'], stdout=binary, check=True)
        executable.chmod(0o755)
        caddy = str(executable)
    if not caddy:
        pytest.skip('Set MAY_TEST_CADDY to run the real mTLS integration test')
    assert Path(caddy).is_file(), 'MAY_TEST_CADDY must point to an executable Caddy binary'
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with socket.socket() as available:
        available.bind(('127.0.0.1', 0))
        port = available.getsockname()[1]
    # Only the test's listener/admin settings differ; the site's TLS policy is the shipped file.
    config = tmp_path / 'Caddyfile'
    config.write_text('{\nadmin off\nauto_https disable_redirects\ndefault_bind 127.0.0.1\n}\n'
                      + (ROOT / 'deploy/mtls/Caddyfile').read_text())
    env = dict(os.environ, MAY_DOMAIN=f'localhost:{port}', MAY_UPSTREAM=f'127.0.0.1:{server.server_port}',
               MAY_TLS_CERT_FILE=str(pki / 'server.pem'), MAY_TLS_KEY_FILE=str(pki / 'server.key'),
               MAY_CLIENT_CA_FILE=str(pki / 'client-ca.pem'), XDG_DATA_HOME=str(tmp_path / 'data'),
               XDG_CONFIG_HOME=str(tmp_path / 'config'))
    app.config.update(SESSION_COOKIE_SECURE=True, REMEMBER_COOKIE_SECURE=True)
    log = (tmp_path / 'caddy.log').open('w+')
    process = subprocess.Popen([caddy, 'run', '--config', str(config), '--adapter', 'caddyfile'],
                               env=env, stdout=log, stderr=log)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                log.seek(0)
                pytest.fail(log.read())
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.2):
                    break
            except OSError:
                time.sleep(.05)
        else:
            pytest.fail('Caddy did not start')

        def context(client=None):
            ctx = ssl.create_default_context(cafile=str(pki / 'server-ca.pem'))
            if client:
                ctx.load_cert_chain(str(pki / f'{client}.pem'), str(pki / f'{client}.key'))
            return ctx

        def request(path='/health', client=None, headers=None):
            req = urllib.request.Request(f'https://localhost:{port}{path}', headers=headers or {})
            # Keep tests independent of developer/CI proxy environment variables.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                urllib.request.HTTPSHandler(context=context(client)))
            return opener.open(req, timeout=5)

        for client, headers in [(None, {}), ('untrusted', {}), ('wrong-purpose', {}),
                                (None, {'X-SSL-Client-Verify': 'SUCCESS', 'X-SSL-Client-DN': 'CN=admin'})]:
            with pytest.raises((urllib.error.URLError, OSError, http.client.HTTPException)):
                request(client=client, headers=headers)
        with request(client='client') as response:
            assert response.status == 200 and json.load(response)['status'] == 'healthy'
        with request('/vehicles/', client='client') as response:
            assert '/auth/login' in response.url  # A device certificate never logs the user into May.
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/health', timeout=5)
        except urllib.error.HTTPError as error:
            assert error.code == 400  # Plain HTTP cannot reach the HTTPS backend route.
        except (OSError, http.client.HTTPException):
            pass
        else:
            pytest.fail('Plain HTTP unexpectedly reached the mTLS listener')
        connection = http.client.HTTPSConnection('localhost', port, context=context('client'), timeout=5)
        connection.request('POST', '/auth/login', body=urllib.parse.urlencode({
            'username': test_user.username, 'password': 'TestPass123!', 'remember': 'on'}),
            headers={'Content-Type': 'application/x-www-form-urlencoded'})
        response = connection.getresponse()
        assert response.status == 302
        cookies = response.headers.get_all('Set-Cookie')
        for name in ('session=', 'remember_token='):
            assert any(cookie.startswith(name) and '; Secure;' in cookie for cookie in cookies)
        connection.close()
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        log.close()


@pytest.mark.parametrize('value,expected', [('true', True), ('false', False), (None, False)])
def test_https_cookie_configuration(tmp_path, value, expected):
    shutil.copy(ROOT / 'config.py', tmp_path / 'config.py')
    env = {'PATH': os.environ['PATH'], 'SECRET_KEY': 'cookie-config-test'}
    if value is not None:
        env['SESSION_COOKIE_SECURE'] = value
    result = subprocess.run([sys.executable, '-c',
        'import config,json; print(json.dumps([config.Config.SESSION_COOKIE_SECURE, config.Config.REMEMBER_COOKIE_SECURE]))'],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=True)
    assert json.loads(result.stdout) == [expected, expected]


def test_mtls_stack_does_not_publish_backend(tmp_path):
    if not shutil.which('docker'):
        pytest.skip('Docker Compose CLI required')
    empty = tmp_path / '.env'
    empty.write_text('')
    env = dict(os.environ, SECRET_KEY='compose-validation-only', MAY_DOMAIN='may.example.com')
    result = subprocess.run(['docker', 'compose', '--env-file', str(empty), '-f',
                             str(ROOT / 'deploy/mtls/compose.yml'), 'config', '--format', 'json'],
                            env=env, capture_output=True, text=True, check=True)
    services = json.loads(result.stdout)['services']
    assert not services['may'].get('ports')
    assert services['may']['environment']['SESSION_COOKIE_SECURE'] == 'true'
    assert {port['target'] for port in services['caddy']['ports']} == {80, 443}
    ca = next(volume for volume in services['caddy']['volumes'] if volume['target'] == '/etc/caddy/client-ca.pem')
    assert ca['read_only'] and not ca.get('bind', {}).get('create_host_path', False)
