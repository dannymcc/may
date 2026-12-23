"""Regression tests for the 0.54.2 security release."""
import html
import io
import json
import re
import zipfile
from email import message_from_string

import pytest
from flask import g

from app import db
from app.models import AppSettings, Document, MaintenanceSchedule, User
from app.routes import auth, documents, expenses, fuel, vehicles
from app.security import STORABLE_UPLOAD_EXTENSIONS, is_storable_upload
from app.services.notifications import NotificationService
from config import PLACEHOLDER_SECRET_KEYS, Config
from tests.test_secret_key_persistence import run_config, run_config_raw


@pytest.fixture
def uploads(app, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    return tmp_path


@pytest.fixture
def csrf_on(app):
    app.config['WTF_CSRF_ENABLED'] = True
    yield
    app.config['WTF_CSRF_ENABLED'] = False


@pytest.fixture
def smtp(monkeypatch):
    """Record outgoing mail instead of sending it."""
    class FakeSMTP:
        hosts, sent = [], []

        def __init__(self, host, port):
            self.hosts.append((host, port))

        def starttls(self): pass
        def login(self, *args): pass
        def quit(self): pass

        def sendmail(self, _sender, to, message):
            self.sent.append((to, message_from_string(message)))

    FakeSMTP.hosts, FakeSMTP.sent = [], []
    monkeypatch.setattr('app.services.notifications.smtplib.SMTP', FakeSMTP)
    return FakeSMTP


def fresh_client(app):
    """A client with no session. The app fixture keeps one app context open, so
    Flask-Login's per-context user has to be forgotten as well."""
    g.pop('_login_user', None)
    return app.test_client()


def page_token(client, path='/auth/settings'):
    page = client.get(path).get_data(as_text=True)
    return re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)


# --- Placeholder signing keys ---------------------------------------------

class TestPlaceholderSecretKey:
    @pytest.mark.parametrize('placeholder', sorted(PLACEHOLDER_SECRET_KEYS))
    def test_placeholder_is_replaced_by_the_persisted_key(self, tmp_path, placeholder):
        result = run_config_raw(tmp_path, env={'SECRET_KEY': placeholder})
        key = json.loads(result.stdout)['SECRET_KEY']
        assert key != placeholder and len(key) == 64
        assert 'published placeholder' in result.stderr
        assert run_config(tmp_path, env={'SECRET_KEY': placeholder})['SECRET_KEY'] == key

    def test_blank_key_from_compose_generates_one(self, tmp_path):
        assert len(run_config(tmp_path, env={'SECRET_KEY': ''})['SECRET_KEY']) == 64

    @pytest.mark.parametrize('name', ['docker-compose.yml', 'docker-compose.staging.yml'])
    def test_compose_files_supply_no_default_key(self, name):
        from pathlib import Path
        text = (Path(__file__).resolve().parent.parent / name).read_text()
        assert 'SECRET_KEY=${SECRET_KEY:-}' in text
        assert 'change-me' not in text


# --- Active content in uploads --------------------------------------------

def backup_zip(files, data=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('data.json', json.dumps(data or {'vehicles': []}))
        for name in files:
            archive.writestr(f'uploads/{name}', b'<script>alert(1)</script>')
    buffer.seek(0)
    return buffer


class TestUploads:
    def test_restore_accepts_every_type_the_forms_accept(self):
        accepted = (documents.ALLOWED_EXTENSIONS | expenses.ALLOWED_EXTENSIONS
                    | fuel.ALLOWED_EXTENSIONS | vehicles.ALLOWED_EXTENSIONS)
        assert accepted == STORABLE_UPLOAD_EXTENSIONS
        assert is_storable_upload('abc_pdf')  # secure_filename() of a non-Latin name

    def test_restore_skips_active_content(self, auth_client, uploads):
        names = ['a.html', 'b.SVG', 'c.xhtml', 'd.pdf', 'e_pdf', 'f.JPG']
        response = auth_client.post('/api/import/backup/preview',
                                    data={'file': (backup_zip(names), 'backup.zip')})
        assert 'not supported: a.html, b.SVG, c.xhtml' in response.get_data(as_text=True)
        auth_client.post('/api/import/backup/execute')
        assert 'not supported: a.html, b.SVG, c.xhtml' in auth_client.get('/dashboard').get_data(as_text=True)
        assert {path.name for path in uploads.iterdir()} == {'d.pdf', 'e_pdf', 'f.JPG'}

    @pytest.mark.parametrize('name', ['x.html', 'x.svg', 'x.xhtml', 'x.xml', 'x_html'])
    def test_active_content_already_stored_is_not_rendered(self, client, uploads, name):
        (uploads / name).write_text('<script>alert(1)</script>')
        response = client.get(f'/api/uploads/{name}')
        assert response.status_code == 200
        assert response.headers['Content-Disposition'].startswith('attachment')
        assert 'sandbox' in response.headers['Content-Security-Policy']
        assert response.headers['X-Content-Type-Options'] == 'nosniff'

    @pytest.mark.parametrize('name', ['x.png', 'x.jpg', 'x.webp', 'x.pdf', 'x.txt'])
    def test_ordinary_uploads_still_open_in_the_browser(self, client, uploads, name):
        (uploads / name).write_bytes(b'data')
        response = client.get(f'/api/uploads/{name}')
        assert response.headers['Content-Disposition'].startswith('inline')
        assert 'Content-Security-Policy' not in response.headers

    def test_non_latin_restored_name_can_be_downloaded(self, client, uploads):
        (uploads / '手册.docx').write_bytes(b'data')
        response = client.get('/api/uploads/手册.docx')
        disposition = response.headers['Content-Disposition']
        assert disposition.startswith('attachment;') and "filename*=UTF-8''" in disposition
        disposition.encode('latin-1')  # what the WSGI server has to do

    def test_svg_logo_keeps_its_type_so_img_tags_show_it(self, client, uploads):
        (uploads / 'logo.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        AppSettings.set('logo_filename', 'logo.svg')
        response = client.get('/api/uploads/logo.svg')
        assert response.status_code == 200
        assert response.mimetype == 'image/svg+xml'
        assert response.headers['Content-Disposition'].startswith('attachment')

    @pytest.mark.parametrize('stored,original,file_type,mimetype,disposition', [
        ('a.txt', 'evil.html', 'html', 'text/plain', 'inline'),
        ('a_pdf', 'evil.html', None, 'application/octet-stream', 'attachment'),
        ('a.docx', 'evil.svg', 'svg', 'application/octet-stream', 'attachment'),
        ('a.pdf', 'manual.pdf', 'pdf', 'application/pdf', 'inline'),
        ('a_pdf', '手册.pdf', 'pdf', 'application/pdf', 'inline'),
    ])
    def test_preview_type_never_comes_from_the_original_name(
            self, auth_client, uploads, test_user, sample_vehicle,
            stored, original, file_type, mimetype, disposition):
        (uploads / stored).write_text('<script>alert(1)</script>')
        document = Document(vehicle_id=sample_vehicle.id, user_id=test_user.id, title='Doc',
                            document_type='other', filename=stored,
                            original_filename=original, file_type=file_type)
        db.session.add(document)
        db.session.commit()
        response = auth_client.get(f'/documents/{document.id}/preview')
        assert response.mimetype == mimetype
        assert response.headers['Content-Disposition'].startswith(disposition)


# --- Maintenance page ------------------------------------------------------

@pytest.mark.parametrize('name', ["x',alert(document.domain),'", 'x" onfocus="alert(1)', "Driver's belt"])
def test_schedule_name_is_data_not_script(auth_client, test_user, sample_vehicle, name):
    db.session.add(MaintenanceSchedule(vehicle_id=sample_vehicle.id, user_id=test_user.id, name=name,
                                       maintenance_type='custom', is_active=True, estimated_cost=12.5))
    db.session.commit()
    page = auth_client.get('/maintenance/').get_data(as_text=True)
    handlers = re.findall(r'onclick="(showCompleteModal[^"]*)"', page)
    assert handlers == ['showCompleteModal(this.dataset.scheduleId, this.dataset.name, this.dataset.cost)']
    assert html.unescape(re.search(r'data-name="([^"]*)"', page).group(1)) == name
    assert 'data-cost="12.5"' in page


# --- CSRF on session-authenticated API routes ------------------------------

def session_api_routes(app):
    """Every changing /api route that does not authenticate by API key."""
    for rule in app.url_map.iter_rules():
        if not rule.endpoint.startswith('api.') or not rule.methods & {'POST', 'PUT', 'PATCH', 'DELETE'}:
            continue
        if getattr(app.view_functions[rule.endpoint], 'uses_api_key', False):
            continue
        yield re.sub(r'<[^>]+>', '1', rule.rule)


class TestApiCsrf:
    def test_every_session_route_refuses_a_missing_token(self, app, admin_client, csrf_on):
        routes = list(session_api_routes(app))
        assert '/api/smtp/test' in routes and len(routes) >= 20
        assert not [route for route in routes if route.startswith('/api/v1/')]
        for route in routes:
            response = admin_client.post(route)
            assert response.status_code == 400, route
            assert response.get_json()['code'] == 'csrf_failed', route

    def test_page_token_is_accepted(self, auth_client, test_user, csrf_on):
        token = page_token(auth_client)
        response = auth_client.post('/api/key/generate', headers={'X-CSRFToken': token})
        assert response.status_code == 200
        assert response.get_json()['api_key'] == test_user.api_key
        dark = test_user.dark_mode
        assert auth_client.post('/api/toggle-dark-mode',
                                headers={'X-CSRFToken': token}).get_json()['dark_mode'] is not dark

    @pytest.mark.parametrize('signed_in', [True, False])
    def test_api_key_clients_need_no_token(self, app, client, auth_client, test_user,
                                           sample_vehicle, csrf_on, signed_in):
        key = test_user.generate_api_key()
        db.session.commit()
        caller = auth_client if signed_in else fresh_client(app)
        for headers in ({'Authorization': f'Bearer {key}'}, {'X-API-Key': key}):
            response = caller.post('/api/v1/vehicles', headers=headers,
                                   json={'name': 'API car', 'vehicle_type': 'car'})
            assert response.status_code == 201, response.get_json()

    def test_reminder_processing_by_key_or_internal_token(self, app, test_user, csrf_on):
        key = test_user.generate_api_key()
        db.session.commit()
        caller = fresh_client(app)
        for headers in ({'Authorization': f'Bearer {key}'}, {'X-Internal-Token': app.config['SECRET_KEY']}):
            assert caller.post('/api/reminders/process', headers=headers).status_code == 200
        assert caller.post('/api/reminders/process').status_code == 401

    def test_home_assistant_writes_need_only_the_api_key(self, app, auth_client, test_user,
                                                        sample_vehicle, csrf_on):
        key = test_user.generate_api_key()
        db.session.commit()
        response = fresh_client(app).post('/api/ha/fuel/add', headers={'Authorization': f'Bearer {key}'},
                                          json={'vehicle_id': sample_vehicle.id, 'date': '2026-12-01', 'odometer': 12000,
                                                'volume': 40, 'price_per_unit': 1.5, 'total_cost': 60})
        assert response.status_code in (200, 201), response.get_json()
        # The session alone is never enough, so there is nothing to forge.
        for rule in app.url_map.iter_rules():
            if rule.endpoint.startswith('homeassistant.'):
                method = 'post' if 'POST' in rule.methods else 'get'
                path = re.sub(r'<[^>]+>', '1', rule.rule)
                g.pop('_login_user', None)
                assert auth_client.get('/auth/settings').status_code == 200
                assert getattr(auth_client, method)(path).status_code == 401, path

    def test_anonymous_callers_are_still_sent_to_sign_in(self, client, csrf_on):
        assert client.post('/api/key/generate').status_code == 302

    def test_import_forms_carry_a_token(self, auth_client, csrf_on):
        page = auth_client.get('/auth/settings').get_data(as_text=True)
        for action in ('hammond', 'clarkson', 'fuelly'):
            form = page[page.index(f'action="/api/import/{action}"'):]
            assert 'name="csrf_token"' in form[:form.index('</form>')]

    def test_station_favourite_accepts_the_page_token(self, auth_client, test_user, csrf_on):
        from app.models import FuelStation
        station = FuelStation(user_id=test_user.id, name='Corner garage')
        db.session.add(station)
        db.session.commit()
        response = auth_client.post(f'/stations/{station.id}/favorite',
                                    headers={'X-CSRFToken': page_token(auth_client, '/stations/')})
        assert response.get_json() == {'success': True, 'is_favorite': True}

    def test_cookie_settings(self):
        assert Config.SESSION_COOKIE_SAMESITE == Config.REMEMBER_COOKIE_SAMESITE == 'Lax'
        assert Config.WTF_CSRF_TIME_LIMIT is None

    @pytest.mark.parametrize('provider', ['smtp', 'resend'])
    def test_smtp_test_sends_with_the_form_but_saves_nothing(self, admin_client, smtp, provider):
        AppSettings.set('email_provider', provider)
        AppSettings.set('smtp_host', 'mail.example.com')
        AppSettings.set('smtp_password', 'saved')
        before = {row.key: row.value for row in AppSettings.query.filter(AppSettings.key.like('smtp%'))}
        response = admin_client.post('/api/smtp/test', data={
            'smtp_host': 'other.example.com', 'smtp_port': '2525', 'smtp_username': 'u',
            'smtp_password': 'p', 'smtp_sender': 'from@example.com', 'smtp_sender_name': 'Garage',
            'smtp_tls': 'true'})
        assert response.get_json() == {'success': True}
        assert smtp.hosts == [('other.example.com', 2525)] * 2
        assert smtp.sent[0][1]['From'] == 'Garage <from@example.com>'
        assert {row.key: row.value
                for row in AppSettings.query.filter(AppSettings.key.like('smtp%'))} == before


# --- Password reset links --------------------------------------------------

class TestResetLink:
    @pytest.fixture(autouse=True)
    def email_settings(self, app, smtp):
        for key, value in {'smtp_host': 'mail.example.com', 'smtp_username': 'u',
                           'smtp_password': 'p', 'smtp_sender': 'may@example.com'}.items():
            AppSettings.set(key, value)
        app.config['PUBLIC_URL'] = ''
        self.app, self.smtp = app, smtp

    def reset_mail(self, user, base_url):
        fresh_client(self.app).post('/auth/forgot-password', base_url=base_url, data={'email': user.email})
        to, message = self.smtp.sent[-1]
        assert to == user.email
        return ''.join(part.get_payload(decode=True).decode() for part in message.walk()
                       if not part.is_multipart())

    def sign_in(self, user, password, base_url):
        client = fresh_client(self.app)
        client.post('/auth/login', base_url=base_url, data={'username': user.username, 'password': password})
        assert client.get('/auth/settings', base_url=base_url).status_code == 200

    def test_forged_host_never_reaches_the_email(self, test_user):
        mail = self.reset_mail(test_user, 'http://evil.example')
        token = re.search(r'/auth/reset-password/([\w-]+)', mail).group(1)
        assert User.get_by_reset_token(token).id == test_user.id
        assert 'evil.example' not in mail and '<a ' not in mail
        assert fresh_client(self.app).get(f'/auth/reset-password/{token}').status_code == 200

    def test_public_url_wins_over_the_request(self, test_user):
        self.app.config['PUBLIC_URL'] = 'https://may.example.com'
        mail = self.reset_mail(test_user, 'http://evil.example')
        assert 'https://may.example.com/auth/reset-password/' in mail and 'evil.example' not in mail

    def test_address_an_admin_uses_is_linked(self, test_user, admin_user):
        self.sign_in(admin_user, 'AdminPass123!', 'http://garage.lan:5050')
        assert 'http://garage.lan:5050/auth/reset-password/' in self.reset_mail(test_user, 'http://garage.lan:5050')
        assert 'evil.example' not in self.reset_mail(test_user, 'http://evil.example')

    def test_address_lost_to_a_concurrent_save_is_added_again(self, admin_user):
        self.sign_in(admin_user, 'AdminPass123!', 'http://garage.lan')
        assert json.loads(AppSettings.get('admin_hosts')) == ['garage.lan']
        self.app.extensions['may_admin_hosts'].clear()
        AppSettings.set('admin_hosts', '["other.lan"]')
        self.sign_in(admin_user, 'AdminPass123!', 'http://garage.lan')
        assert json.loads(AppSettings.get('admin_hosts')) == ['other.lan', 'garage.lan']

    def test_ordinary_user_cannot_vouch_for_an_address(self, test_user):
        self.sign_in(test_user, 'TestPass123!', 'http://evil.example')
        assert 'evil.example' not in self.reset_mail(test_user, 'http://evil.example')
        assert AppSettings.get('admin_hosts') is None
