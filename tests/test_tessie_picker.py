"""The Tessie vehicle picker must treat names from Tessie as plain text.

A car's name can be set by anyone with control of it in Tessie, so building the
picker from an HTML string let that name run as script on the vehicle form.
"""
import re

from app import db
from app.models import AppSettings


def _picker_script(client):
    AppSettings.set('tessie_api_token', 'test-token')
    db.session.commit()
    page = client.get('/vehicles/new').get_data(as_text=True)
    assert 'id="tessie-vehicles-list"' in page
    start = page.index('function fetchTessieVehicles()')
    return page[start:page.index('// Show/hide Tessie section', start)]


def test_picker_never_builds_html_from_tessie_data(auth_client):
    script = _picker_script(auth_client)
    # Only fixed messages may be assigned as HTML.
    assignments = re.findall(r'(?:innerHTML|outerHTML)\s*=\s*(.)', script)
    assert assignments and set(assignments) == {"'"}
    assert '${' not in script
    assert 'insertAdjacentHTML' not in script


def test_picker_sets_the_name_and_vin_as_text(auth_client):
    script = _picker_script(auth_client)
    assert "name.textContent = vehicle.display_name || 'Unnamed Vehicle';" in script
    assert 'vin.textContent = vehicle.vin;' in script
