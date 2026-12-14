"""Fixtures shared across test modules (pytest discovers them here, so modules need not import them)."""

from test_gui_horizon import server  # noqa: F401  console server on a temporary sessions folder
from test_satellite_traceback import archive  # noqa: F401  frozen traceback archive
