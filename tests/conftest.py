"""Tests use local placeholders and may contact loopback test servers only."""
import ipaddress
import os
import socket
import inspect
import pytest


@pytest.fixture(autouse=True)
def isolated_unit_settings(monkeypatch):
    if os.environ.get("WAREHOUSE_SLOTTING_ONLY") == "1":
        return
    from wren_agent.config import settings
    monkeypatch.setattr(settings.llm, 'allow_programmatic_fallback', True)
    monkeypatch.setattr(settings.llm, 'api_key', 'unit-test-placeholder')
    monkeypatch.setattr(settings.llm, 'api_base', 'http://127.0.0.1:1/v1')
    monkeypatch.setattr(settings.llm, 'request_timeout', 1)
    monkeypatch.setattr(settings.llm, 'max_retries', 0)
    monkeypatch.setattr(settings.sm4, 'key', '00000000000000000000000000000000')
    original_connect = socket.socket.connect
    def blocked(self, address):
        if isinstance(address, tuple):
            try:
                if ipaddress.ip_address(address[0]).is_loopback:
                    return original_connect(self, address)
            except ValueError:
                pass
        if inspect.currentframe().f_back.f_code.co_name == '_fallback_socketpair':
            return original_connect(self, address)
        raise AssertionError('Unit tests must mock network adapters')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
