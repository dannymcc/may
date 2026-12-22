"""Read the government's Fuel Finder API without exposing OAuth credentials."""
from datetime import date, datetime
from math import isfinite
from threading import Lock
import time

import requests
from flask import current_app, has_app_context

PRICE_SOURCE = 'uk_fuel_finder'


class FuelFinderError(Exception):
    pass


class FuelFinderService:
    BASE_URL = 'https://www.fuel-finder.service.gov.uk/api/v1'
    REQUEST_INTERVAL = 2.1
    MAX_PAGES = 100
    CACHE_SECONDS = 900
    FUELS = {'E10': 'petrol', 'E5': 'petrol_premium', 'B7': 'diesel',
             'B7_STANDARD': 'diesel', 'B7_PREMIUM': 'diesel_premium', 'SDV': 'diesel_premium'}

    def __init__(self, timeout=15):
        self.client_id = current_app.config.get('FUEL_FINDER_CLIENT_ID', '')
        self.client_secret = current_app.config.get('FUEL_FINDER_CLIENT_SECRET', '')
        self.timeout = timeout
        self.last_request = None
        self.token = None

    @classmethod
    def requested(cls):
        return has_app_context() and bool(current_app.config.get('FUEL_FINDER_CLIENT_ID')
                                        or current_app.config.get('FUEL_FINDER_CLIENT_SECRET'))

    @classmethod
    def configured(cls):
        return has_app_context() and bool(current_app.config.get('FUEL_FINDER_CLIENT_ID')
                                        and current_app.config.get('FUEL_FINDER_CLIENT_SECRET'))

    def _request(self, method, path, **kwargs):
        for attempt in range(3):
            if self.last_request is not None:
                time.sleep(max(0, self.REQUEST_INTERVAL - (time.monotonic() - self.last_request)))
            try:
                response = requests.request(method, self.BASE_URL + path, timeout=self.timeout,
                                            allow_redirects=False, **kwargs)
            except requests.RequestException:
                raise FuelFinderError('Fuel Finder: connection failed or timed out') from None
            finally:
                self.last_request = time.monotonic()
            if response.status_code != 429 or attempt == 2:
                return response
            try:
                wait = float(response.headers.get('Retry-After', 2 ** (attempt + 1)))
                wait = wait if isfinite(wait) else 60
            except (TypeError, ValueError):
                wait = 5
            time.sleep(min(60, max(0, wait)))
        return response

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except ValueError:
            raise FuelFinderError('Fuel Finder: invalid JSON response') from None

    def _authenticate(self):
        if not self.client_id or not self.client_secret:
            raise FuelFinderError('Fuel Finder: configure both client ID and client secret')
        response = self._request('POST', '/oauth/generate_access_token', json={
            'client_id': self.client_id, 'client_secret': self.client_secret,
        })
        if response.status_code != 200:
            raise FuelFinderError(f'Fuel Finder: authentication failed (HTTP {response.status_code})')
        payload = self._json(response)
        payload = payload.get('data', payload) if isinstance(payload, dict) else None
        token = payload.get('access_token') if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise FuelFinderError('Fuel Finder: authentication response has no access token')
        self.token = token

    def _pages(self, path):
        rows, seen = [], set()
        for batch in range(1, self.MAX_PAGES + 1):
            response = self._request('GET', path, params={'batch-number': batch},
                                     headers={'Authorization': 'Bearer ' + self.token})
            if response.status_code == 401:
                self._authenticate()
                response = self._request('GET', path, params={'batch-number': batch},
                                         headers={'Authorization': 'Bearer ' + self.token})
            if response.status_code == 404 and batch > 1:
                return rows
            if response.status_code != 200:
                raise FuelFinderError(f'Fuel Finder: data request failed (HTTP {response.status_code})')
            payload = self._json(response)
            if isinstance(payload, dict):
                payload = payload.get('data')
            if payload == []:
                # Empty batches can be transient. Confirm before accepting EOF.
                response = self._request('GET', path, params={'batch-number': batch},
                                         headers={'Authorization': 'Bearer ' + self.token})
                if response.status_code == 404 and batch > 1:
                    return rows
                if response.status_code != 200:
                    raise FuelFinderError(f'Fuel Finder: data request failed (HTTP {response.status_code})')
                payload = self._json(response)
                if isinstance(payload, dict):
                    payload = payload.get('data')
            if not isinstance(payload, list):
                raise FuelFinderError('Fuel Finder: expected a list of forecourts')
            fingerprint = tuple(str(row.get('node_id')) for row in payload if isinstance(row, dict))
            if payload and fingerprint in seen:
                raise FuelFinderError('Fuel Finder: repeated page; incomplete refresh discarded')
            seen.add(fingerprint)
            rows.extend(row for row in payload if isinstance(row, dict))
            if len(payload) < 500:
                return rows
        raise FuelFinderError('Fuel Finder: page limit reached; incomplete refresh discarded')

    @classmethod
    def normalise(cls, sites, prices):
        by_id = {str(row.get('node_id')): row for row in prices if row.get('node_id')}
        result = []
        today = date.today()
        for site in sites:
            node_id = site.get('node_id')
            if not node_id or site.get('temporary_closure') or site.get('permanent_closure'):
                continue
            location = site.get('location')
            if not isinstance(location, dict):
                continue
            fuels, price_dates = {}, {}
            entries = by_id.get(str(node_id), {}).get('fuel_prices') or []
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                fuel = cls.FUELS.get(str(entry.get('fuel_type')).upper())
                if not fuel:
                    continue
                try:
                    value = float(entry.get('price')) / 100
                    updated = datetime.fromisoformat(str(entry.get('price_last_updated')).replace('Z', '+00:00')).date()
                except (TypeError, ValueError, OverflowError):
                    continue
                if isfinite(value) and value > 0:
                    fuels[fuel] = round(value, 3)
                    price_dates[fuel] = min(updated, today)
            if not fuels:
                continue
            try:
                lat, lon = float(location.get('latitude')), float(location.get('longitude'))
                if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                    lat = lon = None
            except (TypeError, ValueError):
                lat = lon = None
            postcode = str(location.get('postcode') or '')
            result.append({
                'source': PRICE_SOURCE, 'site_id': str(node_id), 'retailer': 'Fuel Finder',
                'brand': site.get('brand_name') or site.get('trading_name'),
                'address': location.get('address_line_1'), 'postcode': postcode,
                'postcode_key': ''.join(c for c in postcode.upper() if c.isalnum()),
                'latitude': lat, 'longitude': lon, 'prices': fuels, 'price_dates': price_dates,
            })
        return result

    @classmethod
    def fetch_forecourts(cls, timeout=None):
        cache = current_app.extensions.setdefault('fuel_finder', {'lock': Lock()})
        with cache['lock']:
            client = cls(timeout or 15)
            key = (client.client_id, client.client_secret)
            if cache.get('key') == key and time.monotonic() < cache.get('expires', 0):
                return cache['forecourts'], []
            try:
                client._authenticate()
                sites = client._pages('/pfs')
                prices = client._pages('/pfs/fuel-prices')
                forecourts = cls.normalise(sites, prices)
                if not forecourts:
                    raise FuelFinderError('Fuel Finder: no usable forecourt prices')
            except FuelFinderError as error:
                return [], [str(error)]
            cache.update(key=key, forecourts=forecourts, expires=time.monotonic() + cls.CACHE_SECONDS)
            return forecourts, []
