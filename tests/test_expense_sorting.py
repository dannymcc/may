"""Column-header sorting on the expense list (#421)."""
import re
from datetime import date

import pytest

from app import db
from app.models import Expense, Vehicle


@pytest.fixture
def expenses(app, test_user, sample_vehicle):
    other = Vehicle(owner_id=test_user.id, name='Alpha Van', vehicle_type='van',
                    fuel_type='diesel', odometer_unit='km')
    db.session.add(other)
    db.session.commit()
    rows = [
        # vehicle, date, category, description, cost, odometer
        (sample_vehicle, date(2026, 1, 10), 'parking', 'zebra car park', 5.0, None),
        (other, date(2026, 3, 1), 'maintenance', 'Brake pads', 120.0, 50000),
        (sample_vehicle, date(2026, 2, 5), 'insurance', 'annual cover', 400.0, 12000),
        (other, date(2026, 2, 20), 'maintenance', 'Wipers', 15.0, 49000),
        (sample_vehicle, date(2026, 2, 20), 'tolls', 'Bridge toll', 2.5, None),
    ]
    for vehicle, when, category, description, cost, odometer in rows:
        db.session.add(Expense(vehicle_id=vehicle.id, user_id=test_user.id, date=when,
                               category=category, description=description,
                               cost=cost, odometer=odometer))
    db.session.commit()
    return rows


def _order(client, query=''):
    body = client.get('/expenses/' + query).get_data(as_text=True)
    found = re.findall(r'<td class="px-6 py-4 text-sm text-gray-900 dark:text-white">([^<]+)</td>', body)
    return [d.strip() for d in found]


class TestSorting:
    def test_default_is_newest_first_with_id_tiebreak(self, auth_client, expenses):
        assert _order(auth_client) == [
            'Brake pads', 'Bridge toll', 'Wipers', 'annual cover', 'zebra car park']

    def test_date_ascending(self, auth_client, expenses):
        assert _order(auth_client, '?sort=date&dir=asc') == [
            'zebra car park', 'annual cover', 'Wipers', 'Bridge toll', 'Brake pads']

    def test_cost(self, auth_client, expenses):
        assert _order(auth_client, '?sort=cost&dir=desc') == [
            'annual cover', 'Brake pads', 'Wipers', 'zebra car park', 'Bridge toll']
        assert _order(auth_client, '?sort=cost&dir=asc')[0] == 'Bridge toll'

    def test_description_is_case_insensitive(self, auth_client, expenses):
        assert _order(auth_client, '?sort=description&dir=asc') == [
            'annual cover', 'Brake pads', 'Bridge toll', 'Wipers', 'zebra car park']

    def test_vehicle_groups_by_name(self, auth_client, expenses):
        order = _order(auth_client, '?sort=vehicle&dir=asc')
        # Alpha Van's two expenses first, newest first within the vehicle.
        assert order[:2] == ['Brake pads', 'Wipers']
        assert order[2:] == ['Bridge toll', 'annual cover', 'zebra car park']

    def test_category_groups_categories_together(self, auth_client, expenses):
        order = _order(auth_client, '?sort=category&dir=asc')
        # Insurance, Maintenance x2 (newest first), Parking, Tolls.
        assert order == ['annual cover', 'Brake pads', 'Wipers', 'zebra car park', 'Bridge toll']
        assert _order(auth_client, '?sort=category&dir=desc')[0] == 'Bridge toll'

    def test_odometer_puts_blank_readings_last(self, auth_client, expenses):
        for direction in ('asc', 'desc'):
            order = _order(auth_client, f'?sort=odometer&dir={direction}')
            assert set(order[3:]) == {'Bridge toll', 'zebra car park'}
        assert _order(auth_client, '?sort=odometer&dir=asc')[:3] == [
            'annual cover', 'Wipers', 'Brake pads']

    def test_unknown_sort_falls_back_to_default(self, auth_client, expenses):
        default = _order(auth_client)
        assert _order(auth_client, '?sort=user_id&dir=asc') == default
        assert _order(auth_client, '?sort=cost;drop table&dir=asc') == default

    def test_bad_direction_uses_column_default(self, auth_client, expenses):
        assert _order(auth_client, '?sort=cost&dir=sideways') == _order(
            auth_client, '?sort=cost&dir=desc')

    def test_sort_combines_with_filters(self, auth_client, expenses):
        assert _order(auth_client, '?category=maintenance&sort=cost&dir=asc') == [
            'Wipers', 'Brake pads']


class TestSortLinks:
    def test_headers_link_and_keep_filters(self, auth_client, expenses):
        body = auth_client.get('/expenses/?category=maintenance&description=b').get_data(as_text=True)
        link = re.search(r'<a href="([^"]+)"\s+data-sort="cost"', body).group(1)
        assert 'sort=cost' in link and 'dir=desc' in link
        assert 'category=maintenance' in link and 'description=b' in link
        for column in ('date', 'vehicle', 'category', 'description', 'odometer', 'cost'):
            assert f'data-sort="{column}"' in body

    def test_active_column_toggles_and_is_marked(self, auth_client, expenses):
        body = auth_client.get('/expenses/?sort=cost&dir=desc').get_data(as_text=True)
        link = re.search(r'<a href="([^"]+)"\s+data-sort="cost"', body).group(1)
        assert 'dir=asc' in link
        assert 'aria-sort="descending"' in body

    def test_default_date_header_offers_ascending(self, auth_client, expenses):
        body = auth_client.get('/expenses/').get_data(as_text=True)
        link = re.search(r'<a href="([^"]+)"\s+data-sort="date"', body).group(1)
        assert 'dir=asc' in link
        # The default sort adds nothing to the filter form.
        assert 'name="sort"' not in body

    def test_filter_form_keeps_sort(self, auth_client, expenses):
        body = auth_client.get('/expenses/?sort=vehicle&dir=asc&category=tolls').get_data(as_text=True)
        assert '<input type="hidden" name="sort" value="vehicle">' in body
        assert '<input type="hidden" name="dir" value="asc">' in body
        clear = re.search(r'<a href="([^"]+)"[^>]*>Clear filters</a>', body).group(1)
        assert 'sort=vehicle' in clear and 'category' not in clear


class TestCategoryFilter:
    def test_filters_by_category(self, auth_client, expenses):
        assert sorted(_order(auth_client, '?category=maintenance')) == ['Brake pads', 'Wipers']

    def test_combines_with_vehicle_filter_and_sort(self, auth_client, expenses):
        van = Vehicle.query.filter_by(name='Alpha Van').one()
        assert _order(auth_client, f'?vehicle={van.id}&category=maintenance&sort=description&dir=desc') == [
            'Wipers', 'Brake pads']
        assert _order(auth_client, f'?vehicle={van.id}&category=tolls') == []

    def test_dropdown_marks_selected_category(self, auth_client, expenses):
        body = auth_client.get('/expenses/?category=mot').get_data(as_text=True)
        assert '<option value="mot" selected>' in body


class TestListStateKept:
    """Editing or deleting from a filtered, sorted list returns to it."""
    QUERY = '?category=maintenance&sort=cost&dir=asc'

    def _expense(self, description):
        return Expense.query.filter_by(description=description).one()

    def test_edit_link_and_form_carry_the_list_state(self, auth_client, expenses):
        body = auth_client.get('/expenses/' + self.QUERY).get_data(as_text=True)
        expense = self._expense('Wipers')
        link = re.search(rf'href="(/expenses/{expense.id}/edit[^"]*)"', body).group(1)
        assert 'list_category=maintenance' in link and 'list_sort=cost' in link
        form = auth_client.get(link.replace('&amp;', '&')).get_data(as_text=True)
        assert '<input type="hidden" name="list_category" value="maintenance">' in form
        assert '<input type="hidden" name="list_dir" value="asc">' in form

    def test_edit_returns_to_filtered_list(self, auth_client, expenses):
        expense = self._expense('Wipers')
        resp = auth_client.post(f'/expenses/{expense.id}/edit', data={
            'vehicle_id': str(expense.vehicle_id), 'date': '2026-02-20', 'category': 'repairs',
            'description': 'Wipers', 'cost': '16', 'list_category': 'maintenance',
            'list_sort': 'cost', 'list_dir': 'asc'})
        location = resp.headers['Location']
        assert 'category=maintenance' in location and 'sort=cost' in location
        assert 'list_' not in location
        # The list state never leaks into the expense itself.
        db.session.refresh(expense)
        assert expense.category == 'repairs'

    def test_delete_returns_to_filtered_list(self, auth_client, expenses):
        body = auth_client.get('/expenses/' + self.QUERY).get_data(as_text=True)
        assert '<input type="hidden" name="list_category" value="maintenance">' in body
        expense = self._expense('Wipers')
        resp = auth_client.post(f'/expenses/{expense.id}/delete', data={
            'list_category': 'maintenance', 'list_sort': 'cost', 'list_dir': 'asc'})
        location = resp.headers['Location']
        assert location.startswith('/expenses/?') and 'category=maintenance' in location

    def test_without_state_returns_to_plain_list(self, auth_client, expenses):
        expense = self._expense('Wipers')
        resp = auth_client.post(f'/expenses/{expense.id}/delete')
        assert resp.headers['Location'] == '/expenses/'
