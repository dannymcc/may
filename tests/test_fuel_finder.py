"""Government OAuth, paging, provider transitions and price-date correctness."""
from datetime import date

import pytest
import requests

from app import db
from app.models import FuelStation, FuelPriceHistory
from app.services import fuel_finder as ff
from app.services.fuel_finder import FuelFinderService
from app.services.uk_fuel_prices import UKFuelPriceService

SITE = {'node_id': 'government-1', 'brand_name': 'Shell', 'location': {
    'postcode': 'SW1A 1AA', 'address_line_1': '123 Main St',
    'latitude': '51.5', 'longitude': '-0.14',
}}
PRICES = {'node_id': 'government-1', 'fuel_prices': [
    {'fuel_type': 'E10', 'price': '139.9', 'price_last_updated': '2026-01-03T12:00:00Z'},
    {'fuel_type': 'B7_STANDARD', 'price': '145.9', 'price_last_updated': '2026-01-04T12:00:00Z'},
]}


class Response:
    def __init__(self, payload, status=200, headers=None):
        self.payload, self.status_code, self.headers = payload, status, headers or {}

    def json(self):
        if self.payload is None:
            raise ValueError('invalid JSON')
        return self.payload


@pytest.fixture
def configured(app, monkeypatch):
    app.config.update(FUEL_FINDER_CLIENT_ID='test-client', FUEL_FINDER_CLIENT_SECRET='private-test-secret')
    monkeypatch.setattr(FuelFinderService, 'REQUEST_INTERVAL', 0)
    monkeypatch.setattr(ff.time, 'sleep', lambda seconds: None)
    return app


def serve(monkeypatch, responses):
    calls = []
    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr(ff.requests, 'request', request)
    return calls


def token(value='test-token'):
    return Response({'data': {'access_token': value, 'expires_in': 3600}})


def test_oauth_paging_and_cache(configured, monkeypatch):
    sites = [dict(SITE, node_id=f'government-{i}') for i in range(500)]
    calls = serve(monkeypatch, [token(), Response(sites), Response([],404), Response([PRICES])])
    rows, errors = FuelFinderService.fetch_forecourts()
    assert not errors and len(rows) == 1
    assert rows[0]['prices'] == {'petrol': 1.399, 'diesel': 1.459}
    assert calls[0][2]['json'] == {'client_id': 'test-client', 'client_secret': 'private-test-secret'}
    assert calls[2][2]['params'] == {'batch-number': 2}
    assert all(call[2]['allow_redirects'] is False for call in calls)
    assert calls[1][2]['headers']['Authorization'] == 'Bearer test-token'
    assert FuelFinderService.fetch_forecourts() == (rows, [])
    assert len(calls) == 4


@pytest.mark.parametrize('response', [Response({'reflected': 'private-test-secret'},401),
    Response(None), requests.ConnectionError('private-test-secret test-token')])
def test_errors_never_expose_credentials(configured, monkeypatch, response):
    serve(monkeypatch, [response])
    rows, errors = FuelFinderService.fetch_forecourts()
    assert rows == [] and errors
    assert 'private-test-secret' not in str(errors) and 'test-token' not in str(errors)


def test_unauthorized_token_is_replaced_once(configured, monkeypatch):
    calls = serve(monkeypatch, [token('expired'), Response({},401), token('fresh'), Response([SITE]), Response([PRICES])])
    assert FuelFinderService.fetch_forecourts()[1] == []
    assert calls[3][2]['headers']['Authorization'] == 'Bearer fresh'


def test_rate_limit_retry_is_bounded(configured, monkeypatch):
    calls = serve(monkeypatch, [Response({},429,{'Retry-After':'0'}) for _ in range(3)])
    rows, errors = FuelFinderService.fetch_forecourts()
    assert not rows and 'HTTP 429' in errors[0]
    assert len(calls) == 3


def test_transient_empty_page_is_retried(configured, monkeypatch):
    serve(monkeypatch, [token(), Response([]), Response([SITE]), Response([PRICES])])
    rows, errors = FuelFinderService.fetch_forecourts()
    assert not errors and len(rows) == 1


def test_partial_credentials_do_not_silently_use_legacy(configured):
    configured.config['FUEL_FINDER_CLIENT_SECRET'] = ''
    rows, errors = UKFuelPriceService.fetch_forecourts()
    assert not rows and 'both client ID and client secret' in errors[0]


def test_provider_transition_retains_price_dates(configured, monkeypatch, test_user):
    station = FuelStation(user_id=test_user.id, name='Shell', postcode='SW1A1AA',
                          price_source='uk_fuel_prices', external_id='legacy-id')
    db.session.add(station)
    db.session.commit()
    serve(monkeypatch, [token(), Response([SITE]), Response([PRICES])])
    stats = UKFuelPriceService.refresh_prices([station])
    assert stats['matched'] == 1 and stats['prices'] == 2
    assert station.price_source == ff.PRICE_SOURCE and station.external_id == 'government-1'
    rows = {r.fuel_type: (r.date, r.price_per_unit) for r in FuelPriceHistory.query.all()}
    assert rows == {'petrol': (date(2026,1,3),1.399), 'diesel': (date(2026,1,4),1.459)}
    # Once pinned in the government namespace, never guess a different site.
    assert UKFuelPriceService.match_forecourt(station, [dict(FuelFinderService.normalise([SITE],[PRICES])[0],site_id='other')]) is None


def test_closed_invalid_and_unknown_fuels_are_skipped():
    assert FuelFinderService.normalise([dict(SITE,permanent_closure=True)], [PRICES]) == []
    invalid = {'node_id': SITE['node_id'], 'fuel_prices': [
        {'fuel_type':'E10','price':'nan','price_last_updated':'2026-01-01'},
        {'fuel_type':'B7_STANDARD','price':'145','price_last_updated':None},
        {'fuel_type':'unknown','price':'140','price_last_updated':'2026-01-01'},
    ]}
    assert FuelFinderService.normalise([SITE], [invalid]) == []


def test_repeated_full_page_discards_partial_data(configured, monkeypatch):
    sites = [dict(SITE,node_id=str(i)) for i in range(500)]
    serve(monkeypatch,[token(),Response(sites),Response(sites)])
    rows, errors = FuelFinderService.fetch_forecourts()
    assert not rows and 'repeated page' in errors[0]


def test_settings_hide_secrets_and_retain_legacy_overrides(configured, admin_client):
    from app.models import AppSettings
    from app.services.uk_fuel_prices import SETTING_FEEDS
    AppSettings.set(SETTING_FEEDS,'Example|https://example.test/prices')
    body = admin_client.get('/auth/settings').get_data(as_text=True)
    assert 'Fuel Finder' in body and 'private-test-secret' not in body and 'test-client' not in body
    admin_client.post('/auth/uk-fuel-settings',data={'uk_fuel_prices_enabled':'on'})
    assert AppSettings.get(SETTING_FEEDS) == 'Example|https://example.test/prices'
