"""Test application instances must not launch live background workers."""
from unittest.mock import patch

from app import create_app, db
from tests.conftest import TestConfig


def test_testing_app_does_not_start_scheduler():
    with patch('app._start_reminder_scheduler') as start:
        app = create_app(TestConfig)
    try:
        start.assert_not_called()
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()
