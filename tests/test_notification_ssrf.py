"""Issue #474: reject SSRF before any HTTP connection, including DNS aliases."""
from io import BytesIO
from unittest.mock import MagicMock, patch
import socket
import pytest
from urllib.error import HTTPError, URLError
from urllib.request import Request

from app import db
from app.services.notifications import NotificationService
from app.services.notification_http import open_notification_url


def answers(*addresses):
    return [(socket.AF_INET6 if ':' in address else socket.AF_INET,
             socket.SOCK_STREAM, 6, '', (address, 443)) for address in addresses]


def wire(status='200 OK', headers=''):
    sock=MagicMock()
    sock.makefile.return_value=BytesIO(f'HTTP/1.1 {status}\r\n{headers}Content-Length: 0\r\n\r\n'.encode())
    return sock


@pytest.mark.parametrize('url',[
    'http://127.0.0.1:8080/topic','http://localhost/topic',
    'http://169.254.169.254/latest/meta-data/','http://192.168.1.20/topic',
    'http://[::1]/topic','https://service.internal/topic',
])
def test_ntfy_blocks_literal_internal_destinations(app,url,monkeypatch):
    monkeypatch.setattr('app.security.ALLOW_SELFHOSTED_WEBHOOK',False)
    with patch('app.services.notifications.open_notification_url') as outgoing:
        success,error=NotificationService.send_ntfy(url,'Title','Message')
    assert not success and error
    outgoing.assert_not_called()


@pytest.mark.parametrize('role',['viewer','contributor','editor'])
def test_notification_test_endpoint_blocks_ssrf_for_every_account_role(auth_client,test_user,role):
    test_user.role=role;db.session.commit()
    with patch('app.services.notifications.open_notification_url') as outgoing:
        response=auth_client.post('/api/notifications/test',data={
            'notification_method':'ntfy','ntfy_topic':'http://169.254.169.254/latest/meta-data/'})
    assert response.status_code==200
    assert response.json['success'] is False
    outgoing.assert_not_called()


def test_saved_notification_settings_cannot_bypass_service_guard(app,test_user):
    test_user.notification_method='ntfy';test_user.ntfy_topic='http://127.0.0.1:8080/topic'
    with patch('app.services.notifications.open_notification_url') as outgoing:
        success,error=NotificationService.send_notification(test_user,'Title','Message')
    assert not success and error
    outgoing.assert_not_called()


@pytest.mark.parametrize('address',['127.0.0.1','169.254.169.254','192.168.1.1','::1','::ffff:127.0.0.1','224.0.0.1','0.0.0.0','100.64.0.1'])
def test_dns_aliases_cannot_reach_nonpublic_addresses(address,monkeypatch):
    monkeypatch.setattr('app.security.ALLOW_SELFHOSTED_WEBHOOK',False)
    with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers(address)),patch('app.services.notification_http.socket.create_connection') as connect:
        with pytest.raises(URLError):open_notification_url(Request('http://notify.example/topic',data=b'message'))
    connect.assert_not_called()


def test_mixed_public_private_dns_answer_is_rejected(monkeypatch):
    monkeypatch.setattr('app.security.ALLOW_SELFHOSTED_WEBHOOK',False)
    with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers('8.8.8.8','127.0.0.1')),patch('app.services.notification_http.socket.create_connection') as connect:
        with pytest.raises(URLError):open_notification_url(Request('https://notify.example/topic',data=b'message'))
    connect.assert_not_called()


def test_http_connects_to_pinned_address_and_keeps_original_host(monkeypatch):
    monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:9999')
    sock=wire()
    with patch('app.services.notification_http.socket.getaddrinfo',side_effect=[answers('8.8.8.8'),answers('127.0.0.1')]) as resolve,patch('app.services.notification_http.socket.create_connection',return_value=sock) as connect:
        with open_notification_url(Request('http://notify.example:8080/topic',data=b'message')) as response:assert response.status==200
    assert resolve.call_count==1
    assert connect.call_args.args[0]==('8.8.8.8',8080)
    sent=b''.join(call.args[0] for call in sock.sendall.call_args_list)
    assert b'Host: notify.example:8080' in sent and b'POST /topic HTTP/1.1' in sent


def test_https_preserves_certificate_checking_sni_and_token():
    sock=wire();context=MagicMock();context.wrap_socket.return_value=sock
    # HTTPSHandler's normal context stays verified. Only replace its socket wrap
    # for the synthetic response, then assert the original TLS hostname is used.
    with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers('8.8.8.8')),patch('app.services.notification_http.socket.create_connection',return_value=sock),patch('http.client._create_https_context',return_value=context):
        request=Request('https://notify.example/topic',data=b'message',headers={'Authorization':'Bearer test-token'})
        with open_notification_url(request) as response:assert response.status==200
    context.wrap_socket.assert_called_once_with(sock,server_hostname='notify.example')
    assert b'Authorization: Bearer test-token' in b''.join(call.args[0] for call in sock.sendall.call_args_list)


@pytest.mark.parametrize('code',[301,302,303,307,308])
def test_redirects_do_not_contact_second_destination_or_forward_token(code):
    sock=wire(f'{code} Redirect','Location: http://127.0.0.1/internal\r\n')
    context=MagicMock();context.wrap_socket.return_value=sock
    with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers('8.8.8.8')) as resolve,patch('app.services.notification_http.socket.create_connection',return_value=sock) as connect,patch('http.client._create_https_context',return_value=context):
        with pytest.raises(HTTPError):open_notification_url(Request('https://notify.example/topic',data=b'message',headers={'Authorization':'Bearer test-token'}))
    assert resolve.call_count==connect.call_count==1


def test_opt_in_retains_private_ntfy_and_webhook_support(monkeypatch):
    monkeypatch.setattr('app.security.ALLOW_SELFHOSTED_WEBHOOK',True)
    for url in ('http://192.168.1.20/topic','http://ntfy.local/topic'):
        sock=wire()
        with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers('192.168.1.20')),patch('app.services.notification_http.socket.create_connection',return_value=sock) as connect:
            with open_notification_url(Request(url,data=b'message')) as response:assert response.status==200
        assert connect.call_args.args[0]==('192.168.1.20',80)


def test_opt_in_does_not_allow_loopback_or_link_local_aliases(monkeypatch):
    monkeypatch.setattr('app.security.ALLOW_SELFHOSTED_WEBHOOK',True)
    for address in ('127.0.0.1','169.254.169.254','::1'):
        with patch('app.services.notification_http.socket.getaddrinfo',return_value=answers(address)),patch('app.services.notification_http.socket.create_connection') as connect:
            with pytest.raises(URLError):open_notification_url(Request('http://notify.example/topic',data=b'message'))
        connect.assert_not_called()


def test_https_connection_uses_default_certificate_verification():
    import ssl
    from http.client import HTTPSConnection
    from app.services.notification_http import _connection
    connection=_connection(HTTPSConnection,'notify.example',('8.8.8.8',))
    assert connection._context.check_hostname is True
    assert connection._context.verify_mode==ssl.CERT_REQUIRED


def test_invalid_ntfy_does_not_send_empty_topic(app):
    with patch('app.services.notifications.open_notification_url') as outgoing:
        success,error=NotificationService.send_ntfy('   ','Title','Message')
    assert not success and error
    outgoing.assert_not_called()
