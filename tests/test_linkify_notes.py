"""Clickable http(s) links in notes and descriptions (#395)."""
from datetime import date

import pytest
from markupsafe import Markup

from app import db
from app.models import Expense, Note
from app.utils import linkify

REL = 'rel="noopener noreferrer nofollow"'


def _href(url):
    return f'<a href="{url}" target="_blank" {REL}'


class TestLinkify:
    def test_plain_text_is_unchanged(self):
        assert str(linkify('Topped up the coolant')) == 'Topped up the coolant'

    def test_none_is_empty(self):
        assert linkify(None) == ''

    def test_returns_markup(self):
        assert isinstance(linkify('https://example.com'), Markup)

    def test_http_and_https_are_linked(self):
        out = str(linkify('Invoice http://paperless.lan/doc/1 and https://example.com/a?b=1'))
        assert _href('http://paperless.lan/doc/1') in out
        assert _href('https://example.com/a?b=1') in out
        assert out.count('<a ') == 2

    def test_link_opens_new_tab_safely(self):
        out = str(linkify('https://example.com'))
        assert 'target="_blank"' in out
        assert REL in out

    def test_ampersand_is_escaped_in_href(self):
        out = str(linkify('https://example.com/?a=1&b=2'))
        assert 'href="https://example.com/?a=1&amp;b=2"' in out

    def test_markup_in_text_is_escaped(self):
        out = str(linkify('<script>alert(1)</script> https://example.com'))
        assert '<script>' not in out
        assert '&lt;script&gt;alert(1)&lt;/script&gt;' in out
        assert _href('https://example.com') in out

    @pytest.mark.parametrize('text', [
        'javascript:alert(1)',
        'JavaScript:alert(document.cookie)',
        'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==',
        'vbscript:msgbox(1)',
        'ftp://example.com/file',
        'http://',
    ])
    def test_non_web_schemes_are_not_linked(self, text):
        out = str(linkify(text))
        assert '<a' not in out

    def test_double_quote_cannot_break_out_of_href(self):
        out = str(linkify('https://example.com/a"onmouseover="alert(1)'))
        assert _href('https://example.com/a') + ' ' in out
        assert 'onmouseover="' not in out
        assert '&#34;onmouseover=&#34;alert(1)' in out

    def test_single_quote_and_angle_bracket_end_the_url(self):
        out = str(linkify("https://example.com/x'><img src=x onerror=alert(1)>"))
        assert _href('https://example.com/x') in out
        assert '<img' not in out
        assert '&lt;img src=x onerror=alert(1)&gt;' in out

    def test_markup_input_is_still_escaped(self):
        # A value already marked safe must not slip markup through.
        out = str(linkify(Markup('<b>bold</b>')))
        assert '<b>' not in out

    def test_trailing_punctuation_is_left_outside(self):
        out = str(linkify('See https://example.com/doc. Then (https://example.com/two), done!'))
        assert _href('https://example.com/doc') in out
        assert '</a>. Then (' in out
        assert _href('https://example.com/two') in out
        assert '</a>), done!' in out

    def test_balanced_parentheses_stay_in_the_url(self):
        out = str(linkify('https://en.wikipedia.org/wiki/Foo_(bar)'))
        assert _href('https://en.wikipedia.org/wiki/Foo_(bar)') in out

    def test_newlines_are_preserved(self):
        out = str(linkify('first line\nhttps://example.com\nlast line'))
        assert out.startswith('first line\n<a ')
        assert out.endswith('</a>\nlast line')
        assert '<br' not in out


class TestPagesRenderLinks:
    def test_vehicle_notes(self, auth_client, sample_vehicle):
        sample_vehicle.notes = 'Logbook: https://paperless.lan/documents/7/ <b>x</b>'
        db.session.commit()
        html = auth_client.get(f'/vehicles/{sample_vehicle.id}').get_data(as_text=True)
        assert _href('https://paperless.lan/documents/7/') in html
        assert '&lt;b&gt;x&lt;/b&gt;' in html

    def test_expense_notes(self, auth_client, sample_expense):
        sample_expense.notes = 'Receipt https://paperless.lan/documents/8/'
        db.session.commit()
        html = auth_client.get('/expenses/').get_data(as_text=True)
        assert _href('https://paperless.lan/documents/8/') in html

    def test_timeline_notes(self, auth_client, sample_vehicle, test_user):
        db.session.add(Expense(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                               date=date(2024, 2, 1), category='maintenance',
                               description='Brakes', cost=100,
                               notes='Invoice https://paperless.lan/documents/9/'))
        db.session.commit()
        html = auth_client.get(f'/timeline/{sample_vehicle.id}').get_data(as_text=True)
        assert _href('https://paperless.lan/documents/9/') in html

    def test_notes_page(self, auth_client, sample_vehicle, test_user):
        db.session.add(Note(vehicle_id=sample_vehicle.id, user_id=test_user.id,
                            title='Docs', content='See https://paperless.lan/documents/10/'))
        db.session.commit()
        html = auth_client.get('/notes/').get_data(as_text=True)
        assert _href('https://paperless.lan/documents/10/') in html

    def test_form_textarea_is_not_linkified(self, auth_client, sample_vehicle):
        sample_vehicle.notes = 'https://paperless.lan/documents/7/'
        db.session.commit()
        html = auth_client.get(f'/vehicles/{sample_vehicle.id}/edit').get_data(as_text=True)
        assert _href('https://paperless.lan/documents/7/') not in html
