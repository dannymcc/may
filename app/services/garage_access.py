"""Garage selection affects lists only; authorisation always uses all accessible vehicles."""
from flask import session, has_request_context


def selection(user):
    garages = user.get_garages()
    value = session.get('garage_selection', 'all') if has_request_context() else 'all'
    if value not in ('all', 'ungrouped') and value not in {str(g.id) for g in garages}:
        value = 'all'
        session.pop('garage_selection', None)
    return value, garages


def selected_vehicles(user):
    value, _ = selection(user)
    vehicles = user.get_all_vehicles()
    if value == 'all':
        return vehicles
    return [v for v in vehicles if (v.garage_id is None if value == 'ungrouped' else str(v.garage_id) == value)]


def garage_record(garage, user):
    return {'identity': garage.identity, 'name': garage.name,
            'members': [{'username': m.user.username, 'role': m.role} for m in garage.members]
            if garage.can_manage(user) else []}
