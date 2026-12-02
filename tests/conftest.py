"""Shared pytest hooks."""
from __future__ import annotations

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Skip, rather than fail, a test that needs symlink rights Windows has not granted.

    Creating a symlink or junction on Windows needs Developer Mode or an
    elevated shell (WinError 1314). The link-refusal tests are skipped there;
    turn on Developer Mode to run them.
    """
    try:
        return (yield)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("creating symlinks needs Windows Developer Mode or an elevated shell")
        raise
