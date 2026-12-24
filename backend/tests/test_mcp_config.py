import pytest
from pydantic import ValidationError
from app.core.config import Settings


def enabled(**changes):
    return Settings(_env_file=None, mcp_enabled=True, redis_url='redis://127.0.0.1:6379/15',
                    mcp_venue_service_token='venue-test', mcp_billing_service_token='billing-test', **changes)


def test_mcp_defaults_are_off_and_missing_credentials_fail_closed():
    assert Settings(_env_file=None).mcp_enabled is False
    with pytest.raises(ValidationError):
        Settings(_env_file=None, mcp_enabled=True)
    cfg = enabled()
    assert cfg.mcp_venue_url == 'http://127.0.0.1:8101/api/v1/mcp'
    assert 'venue-test' not in repr(cfg)


@pytest.mark.parametrize('url', ['http://example.com/api/v1/mcp', 'http://user:pass@127.0.0.1/mcp',
                                 'file:///tmp/mcp', 'http://127.0.0.1/mcp?token=secret'])
def test_internal_endpoints_reject_remote_hosts_and_embedded_secrets(url):
    with pytest.raises(ValidationError):
        enabled(mcp_venue_url=url)
