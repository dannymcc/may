"""Shared utility helpers for May."""

import math
import re
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone

from markupsafe import Markup, escape


def parse_decimal(value, default=None):
    """Parse a user-entered number into a float, tolerating locale variations.

    Web browsers submit the raw text of ``inputmode="decimal"`` fields, and users
    in non-US locales frequently type a comma as the decimal separator (e.g. the
    German ``9,99`` for 9.99). Plain ``float()`` rejects those. This helper accepts:

    - Period decimals: ``"9.99"`` -> 9.99 (unchanged behaviour)
    - Comma decimals: ``"9,99"`` -> 9.99
    - Grouped values with a decimal comma: ``"1.234,56"`` -> 1234.56
    - Grouped values with a decimal period: ``"1,234.56"`` -> 1234.56
    - Values already numeric (int/float) are returned as float

    Empty / missing input returns ``default`` (``None`` by default) so callers can
    drop the ``... if request.form.get('x') else None`` guards.

    Non-numeric or malformed grouped input raises ``ValueError`` (matching ``float()``), so
    existing error handling in the routes continues to work.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        # Guard against bools sneaking in as "numbers".
        raise ValueError(f"Cannot parse boolean {value!r} as a decimal")
    if isinstance(value, (int, float)):
        return float(value)

    s = str(value).strip()
    if s == '' or s == 'None':
        # A literal "None" is a server-rendered artefact of a NULL field (a
        # user wouldn't type it), so treat it as absent rather than invalid
        # (issues #217, #241).
        return default

    # Preserve a leading sign, strip spaces used as grouping separators.
    s = s.replace(' ', '').replace(' ', '')

    has_dot = '.' in s
    has_comma = ',' in s

    # If both separators are present, ensure the layout is a valid mixed
    # grouping (either dot as thousands + comma as decimal, or comma as
    # thousands + dot as decimal). Reject malformed mixes such as "1,23.45".
    if has_dot and has_comma and not (
        re.fullmatch(r'[+-]?\d{1,3}(?:\.\d{3})+,\d+', s)
        or re.fullmatch(r'[+-]?\d{1,3}(?:,\d{3})+\.\d+', s)
    ):
        raise ValueError(f"Cannot parse malformed grouped decimal {value!r}")
    # Legacy check: multiple commas without a dot must follow comma-thousands
    # grouping (e.g. "1,234,567" or "1,234,567.89").
    elif s.count(',') > 1 and not re.fullmatch(
        r'[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?', s
    ):
        raise ValueError(f"Cannot parse malformed grouped decimal {value!r}")

    if has_dot and has_comma:
        # Both separators present: the right-most one is the decimal separator,
        # the other is a thousands separator to be removed.
        if s.rfind(',') > s.rfind('.'):
            # e.g. "1.234,56" -> decimal comma
            s = s.replace('.', '').replace(',', '.')
        else:
            # e.g. "1,234.56" -> decimal period
            s = s.replace(',', '')
    elif has_comma:
        if s.count(',') > 1:
            # Multiple commas can only be thousands separators, e.g. "1,234,567".
            s = s.replace(',', '')
        else:
            # A single comma is treated as a decimal separator, e.g. "9,99".
            s = s.replace(',', '.')
    # Only a period (or no separator) is left as-is: standard float parsing.

    return float(s)


def parse_fuel_level(value, default=None):
    """Parse a fuel gauge reading as a percentage of a full tank (#273).

    Accepts the same locale variations as :func:`parse_decimal`. Empty / missing
    input returns ``default``. Anything outside 0-100 raises ``ValueError``, so
    callers can report it alongside their other validation failures.
    """
    level = parse_decimal(value, default)
    if level is None:
        return default
    if level < 0 or level > 100:
        raise ValueError(f"Fuel level {level!r} is outside 0-100")
    return level


def fuel_total_cost(volume, price_per_unit, discount_per_unit=None, discount_amount=None):
    """Amount paid for a fill-up, after its discounts (#209, #416).

    The per-unit discount comes off the pump price and the flat discount off
    the whole fill-up: ``volume x (price - per-unit discount) - flat discount``.
    The result never goes below zero.
    """
    effective_price = price_per_unit - (discount_per_unit or 0)
    return round(max(volume * effective_price - (discount_amount or 0), 0), 2)


def fuel_price_per_unit(volume, total_cost, discount_per_unit=None, discount_amount=None):
    """Pump price derived from the amount paid: :func:`fuel_total_cost` reversed.

    Both discounts were taken off before ``total_cost`` was paid, so they are
    added back to recover the price per unit shown at the pump.
    """
    return round((total_cost + (discount_amount or 0)) / volume + (discount_per_unit or 0), 3)


# Ceiling for a fill-up's exchange rate (#417). Rates span roughly 1e-5 (a
# Vietnamese dong in pounds) to 1e5 (a Kuwaiti dinar in dong), so this only
# catches a slipped decimal point or a pasted number that is not a rate at all.
MAX_EXCHANGE_RATE = 1_000_000

_CURRENCY_CODE_RE = re.compile(r'[A-Z]{3}')


def clean_currency_code(value):
    """A currency code as three upper-case letters, or None when blank (#417).

    Raises ``ValueError`` for anything that is not three letters A-Z.
    """
    if value is None:
        return None
    code = str(value).strip().upper()
    if not code:
        return None
    if not _CURRENCY_CODE_RE.fullmatch(code):
        raise ValueError(f"Invalid currency code {value!r}")
    return code


def parse_exchange_rate(value):
    """An exchange rate as a float, or None when blank (#417).

    The rate is how many units of the user's own currency one unit of the
    currency paid in is worth. It has to be finite, above zero and no more
    than :data:`MAX_EXCHANGE_RATE`; anything else raises ``ValueError``.
    """
    rate = parse_decimal(value)
    if rate is None:
        return None
    if not math.isfinite(rate) or rate <= 0 or rate > MAX_EXCHANGE_RATE:
        raise ValueError(f"Exchange rate {value!r} is out of range")
    return rate


def currency_conversion(code, rate, home_currency):
    """The ``(code, rate)`` a fill-up was converted with, or ``(None, None)``.

    A conversion needs both a valid code and a valid rate, and does not apply
    when the code is the user's own currency. Invalid values raise
    ``ValueError`` from :func:`clean_currency_code` or
    :func:`parse_exchange_rate`.
    """
    rate = parse_exchange_rate(rate)
    if rate is None:
        return None, None
    code = clean_currency_code(code)
    if code is None:
        raise ValueError("A currency code is required with an exchange rate")
    if code == (home_currency or '').strip().upper():
        return None, None
    return code, rate


def convert_currency(amount, rate, places=2):
    """``amount`` converted at ``rate``, rounded half up to ``places`` (#417).

    Works in decimal so that 52.30 at 0.85 comes to 44.46, as on paper,
    rather than the 44.45 binary floating point would round 44.455 down to.
    """
    exact = Decimal(repr(float(amount))) * Decimal(repr(float(rate)))
    return float(exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def format_exchange_rate(rate):
    """An exchange rate for display, with no trailing zeros (#417).

    Keeps four significant figures for rates below one, so a rate such as
    0.0000312 still reads as a rate rather than as zero.
    """
    if rate is None:
        return ''
    if rate >= 1:
        places = 4
    else:
        places = 3 - math.floor(math.log10(rate))
    return f'{rate:.{places}f}'.rstrip('0').rstrip('.')

# Locales whose calendars conventionally start the week on Sunday. Everything
# else (the ISO 8601 default used across most of Europe) starts on Monday.
_SUNDAY_FIRST_LOCALES = {'en', 'ja', 'ko', 'zh', 'pt'}

# Territory-specific exceptions to the base-language rule above: these regions
# use Monday-first calendars even though their base language defaults to Sunday
# (e.g. en-GB vs en-US, pt-PT vs pt-BR).
_MONDAY_FIRST_TAGS = {'en-gb', 'en-ie', 'en-au', 'en-nz', 'en-za', 'pt-pt', 'zh-cn'}


def first_day_of_week(locale):
    """Return the first day of the week for a locale (0 = Sunday, 1 = Monday).

    Uses a small locale -> first-day mapping. Full tags are checked first so
    territories can override their base language (``en-GB`` -> Monday), then
    region-agnostic codes resolve by base language (``de-DE`` -> ``de``).
    Unknown locales default to Monday, matching ISO 8601 and most non-US
    conventions.
    """
    if not locale:
        return 1
    tag = re.sub(r'_', '-', str(locale).strip().lower())
    if tag in _MONDAY_FIRST_TAGS:
        return 1
    base = tag.split('-', 1)[0]
    return 0 if base in _SUNDAY_FIRST_LOCALES else 1


def utcnow():
    """The current UTC time as a *naive* :class:`~datetime.datetime`.

    A drop-in replacement for ``datetime.utcnow()``, which Python 3.12
    deprecates. The obvious substitute, ``datetime.now(timezone.utc)``, is
    timezone-aware, and every ``db.DateTime`` column in this application holds
    naive UTC: storing an aware value would leave new rows carrying an offset
    that older rows do not, and comparing the two raises ``TypeError``. So the
    offset is computed and then dropped, leaving the same value ``utcnow()``
    produced.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utcfromtimestamp(timestamp):
    """A POSIX ``timestamp`` as a *naive* UTC datetime.

    The counterpart to :func:`utcnow` for the equally deprecated
    ``datetime.utcfromtimestamp()``; see that function for why the result is
    naive.
    """
    return datetime.fromtimestamp(timestamp, timezone.utc).replace(tzinfo=None)


def shared_reading_unit(vehicles, distance_unit):
    """The unit a total across ``vehicles`` can honestly carry (#324).

    A total over vehicles that all meter the same way is fine: distance
    vehicles sum in ``distance_unit`` — the account preference their figures
    were converted into — and hours vehicles in engine hours. Mix the two and
    the sum is meaningless, so this returns ``None`` and the caller says so
    rather than stamping a distance unit on it.
    """
    metering = {vehicle.tracks_hours() for vehicle in vehicles if vehicle is not None}
    if len(metering) != 1:
        return None
    return 'h' if metering.pop() else distance_unit


# A web address in free text: http(s) only, so a ``javascript:`` or ``data:``
# URL is never made clickable. Whitespace, angle brackets and quotes end it,
# which keeps a stray quote from carrying the rest of the note into the href.
_LINK_RE = re.compile(r"\bhttps?://[^\s<>\"'`]+", re.IGNORECASE)
_LINK_TRAILING = '.,;:!?*'
_LINK_CLOSERS = {')': '(', ']': '['}


def _split_trailing(url):
    """Separate sentence punctuation from the end of a matched URL.

    ``See https://example.com/doc.`` links ``https://example.com/doc``; a
    closing bracket stays only when the URL opened one itself, so a link in
    parentheses loses the parenthesis but a Wikipedia-style ``(foo)`` keeps it.
    """
    trailing = ''
    while url:
        last = url[-1]
        if last in _LINK_TRAILING:
            pass
        elif last in _LINK_CLOSERS and url.count(last) > url.count(_LINK_CLOSERS[last]):
            pass
        else:
            break
        trailing = last + trailing
        url = url[:-1]
    return url, trailing


def linkify(text):
    """Render free text with its http(s) URLs as links that open a new tab (#395).

    The text is escaped piece by piece and only the matched URLs are wrapped,
    so markup in a note is shown as typed. Newlines are left alone: the
    templates already preserve them with ``whitespace-pre-line``/``pre-wrap``.
    """
    if text is None:
        return Markup('')
    text = str(text)
    parts = []
    position = 0
    for match in _LINK_RE.finditer(text):
        url, trailing = _split_trailing(match.group(0))
        if not url.split('://', 1)[1]:
            continue
        parts.append(escape(text[position:match.start()]))
        parts.append(Markup(
            '<a href="{0}" target="_blank" rel="noopener noreferrer nofollow" '
            'class="text-primary-600 dark:text-primary-400 hover:underline break-all">{0}</a>'
        ).format(url))
        parts.append(escape(trailing))
        position = match.end()
    parts.append(escape(text[position:]))
    return Markup('').join(parts)

