"""Portable summary cards with no browser, remote requests or uploaded assets."""
from io import BytesIO
from datetime import date
from PIL import Image, ImageDraw, ImageFont
from flask_babel import gettext as _


def render_summary(vehicle, user, image_format):
    image = Image.new('RGB', (1200, 1000), '#f8fafc')
    draw = ImageDraw.Draw(image)
    def font(size):
        try:
            return ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc' if user.language in ('zh', 'ja', 'ko') else 'DejaVuSans.ttf', size)
        except OSError:
            return ImageFont.load_default(size=size)
    def text(x, y, value, size=28, color='#111827', width=1080):
        value = str(value)
        while draw.textlength(value, font=font(size)) > width and len(value) > 1:
            value = value[:-2] + '…'
        draw.text((x, y), value, font=font(size), fill=color)
    draw.rectangle((0, 0, 1200, 14), fill='#0284c7')
    text(60, 55, vehicle.name, 44)
    text(60, 120, ' · '.join(v for v in [vehicle.registration, vehicle.custodian,
         vehicle.garage.name if vehicle.garage else None] if v), 24, '#4b5563')
    unit = vehicle.get_reading_unit()
    items = [(_('Total cost'), f'{vehicle.get_total_cost():,.2f} {user.currency}'),
             (vehicle.get_span_label() if vehicle.tracks_hours() else _('Total Distance'), f'{vehicle.get_total_distance(vehicle.get_effective_odometer_unit()):,.1f} {unit}'),
             (vehicle.get_reading_label(), f'{vehicle.get_last_odometer():,.1f} {unit}'),
             (_('Fuel'), f'{vehicle.get_total_fuel_cost():,.2f} {user.currency}'),
             (_('Expenses'), f'{vehicle.get_total_expense_cost():,.2f} {user.currency}'),
             (_('Charging'), f'{vehicle.get_total_charging_cost():,.2f} {user.currency}')]
    for i, (label, value) in enumerate(items):
        x, y = 60 + (i % 2)*550, 210 + (i//2)*210
        draw.rounded_rectangle((x, y, x+530, y+180), radius=16, fill='white', outline='#e5e7eb')
        text(x+24, y+24, label, 24, '#6b7280', 480)
        text(x+24, y+78, value, 34, width=480)
    text(60, 890, _('Vehicle summary') + ' · ' + date.today().isoformat(), 22, '#6b7280')
    output = BytesIO()
    image.save(output, format='PNG' if image_format=='png' else 'JPEG', quality=92)
    return output.getvalue()
