import os

import pytest

from qa.offline import install_egress_guard


def pytest_sessionstart(session):
    install_egress_guard()


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    executable = os.environ.get("APEX_CHROMIUM_EXECUTABLE")
    if executable:
        return {**browser_type_launch_args, "executable_path": executable}
    return browser_type_launch_args


def pytest_addoption(parser):
    parser.addoption("--commercial-root", default="static/commercial")
    parser.addoption(
        "--tenant-fixture-plugin",
        action="store_true",
        help="Enable the integrated tenancy fixture (calls the real tenant API).",
    )


def pytest_configure(config):
    # The integrated fixture lives at the repository root because it imports the
    # application modules; register its fixture only when the option is set.
    if config.getoption("--tenant-fixture-plugin", default=False):
        from tenancy_world import tenant_world  # noqa: F401
        config.pluginmanager.register(
            type("TenantPlugin", (), {"tenant_world": tenant_world}), "tenant-world"
        )
