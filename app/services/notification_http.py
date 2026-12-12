"""Direct HTTP delivery for user-selected notification destinations.

Resolve once, reject unsafe answers, and connect only to those numeric addresses.
The original hostname still supplies HTTP Host, TLS SNI and certificate checking.
Redirects and environment proxies cannot choose a different destination.
"""
import ipaddress
import socket
from http.client import HTTPConnection, HTTPSConnection
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPHandler, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, build_opener

import app.security as security


def _allowed_address(value):
    address = ipaddress.ip_address(value)
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (address.is_loopback or address.is_link_local or address.is_reserved
            or address.is_multicast or address.is_unspecified):
        return False
    return address.is_global or (security.ALLOW_SELFHOSTED_WEBHOOK and address.is_private)


def _resolve(url):
    valid, error = security.validate_webhook_url(url)
    if not valid:
        raise URLError(error)
    parsed = urlsplit(url)
    if parsed.username is not None or parsed.password is not None or '%' in parsed.hostname:
        raise URLError('Invalid notification URL')
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == 'https' else 80)
    if not 1 <= port <= 65535:
        raise URLError('Invalid notification port')
    try:
        answers = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        raise URLError('Unable to resolve notification host') from None
    addresses = tuple(dict.fromkeys(answer[4][0] for answer in answers))
    if not addresses or not all(_allowed_address(address) for address in addresses):
        raise URLError('Notification URL cannot point to private or reserved IP addresses')
    return addresses


def _connection(connection_type, host, addresses, **kwargs):
    connection = connection_type(host, **kwargs)

    def connect(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
        # http.client uses this per-connection hook before wrapping HTTPS with
        # the original hostname. Never resolve that hostname again at connect.
        last_error = None
        for numeric in addresses:
            try:
                return socket.create_connection((numeric, address[1]), timeout, source_address)
            except OSError as error:
                last_error = error
        raise last_error

    connection._create_connection = connect
    return connection


class _HTTP(HTTPHandler):
    def __init__(self, addresses):
        super().__init__()
        self.addresses = addresses

    def http_open(self, request):
        return self.do_open(lambda host, **kwargs: _connection(
            HTTPConnection, host, self.addresses, **kwargs), request)


class _HTTPS(HTTPSHandler):
    def __init__(self, addresses):
        super().__init__()
        self.addresses = addresses

    def https_open(self, request):
        return self.do_open(lambda host, **kwargs: _connection(
            HTTPSConnection, host, self.addresses, **kwargs), request, context=self._context)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def open_notification_url(request, timeout=10):
    addresses = _resolve(request.full_url)
    opener = build_opener(ProxyHandler({}), _HTTP(addresses), _HTTPS(addresses), _NoRedirect())
    return opener.open(request, timeout=timeout)
