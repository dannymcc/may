"""The Space separator uses a normal-width no-break space.

A narrow no-break space (U+202F) left large numbers looking cramped. U+00A0 is
as wide as an ordinary space and still keeps a number on one line.
"""
import pytest
from flask_login import login_user

from app import db
from app.models import OdometerReading


def _render(app, user, name, value, separator, round_costs=False, **kwargs):
    with app.test_request_context():
        user.thousand_separator = separator
        user.round_costs = round_costs
        login_user(user)
        return app.jinja_env.filters[name](value, **kwargs)


def test_space_uses_a_normal_width_no_break_space(app, test_user):
    assert _render(app, test_user, 'money', 5686685, 'space') == '5\u00a0686\u00a0685.00'
    assert _render(app, test_user, 'groupnum', 5686685, 'space') == '5\u00a0686\u00a0685'


def test_space_with_rounded_costs_and_decimals(app, test_user):
    assert _render(app, test_user, 'money', 5686685.4, 'space', round_costs=True) == '5\u00a0686\u00a0685'
    assert _render(app, test_user, 'groupnum', 1000.5, 'space', decimals=1) == '1\u00a0000.5'


@pytest.mark.parametrize('separator, money, rounded, number', [
    ('none', '5686685.00', '5686685', '5686685'),
    ('comma', '5,686,685.00', '5,686,685', '5,686,685'),
    ('period', '5.686.685,00', '5.686.685', '5.686.685'),
])
def test_other_separators_are_unchanged(app, test_user, separator, money, rounded, number):
    assert _render(app, test_user, 'money', 5686685, separator) == money
    assert _render(app, test_user, 'money', 5686685, separator, round_costs=True) == rounded
    assert _render(app, test_user, 'groupnum', 5686685, separator) == number


def test_vehicle_list_shows_the_wider_space(auth_client, test_user, sample_vehicle):
    test_user.thousand_separator = 'space'
    db.session.add(OdometerReading(vehicle_id=sample_vehicle.id, date=sample_vehicle.created_at.date(),
                                   reading=686685))
    db.session.commit()
    html = auth_client.get('/vehicles/').get_data(as_text=True)
    assert '686\u00a0685 km' in html
    assert '\u202f' not in html
