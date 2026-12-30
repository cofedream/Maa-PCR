"""Player-facing Python text follows PI_CLIENT_LANGUAGE through the real wordlist.

The GUI publishes the startup language into the process environment for its own
Python children (PCR Agent, calculator, preflight); these tests exercise the
same environment switch against the shipped keyed assets/i18n/zh-CN.json and
zh-Hant.json catalogs so a broken translation or a wrong language key fails here
instead of in the GUI.
"""
from __future__ import annotations

import pytest

from pcr_maa import gui_contract, i18n


@pytest.fixture(autouse=True)
def clean_language(monkeypatch):
    i18n.reset_for_tests()
    monkeypatch.delenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, raising=False)
    yield
    i18n.reset_for_tests()


def test_error_page_is_traditional_when_client_language_is_traditional(monkeypatch):
    monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, 'zh_hant')
    i18n.reset_for_tests()
    text = gui_contract.result_text({'error': 'owner_denied'})
    assert '當前啟動許可或裝置綁定未通過驗證。' in text
    assert '本次执行已停止' not in text
    assert not i18n.missing_keys()


def test_error_page_keeps_simplified_source_without_the_environment(monkeypatch):
    text = gui_contract.result_text({'error': 'owner_denied'})
    assert '当前启动许可或设备绑定未通过核验。' in text
    assert '本次执行已停止' in text
    assert not i18n.missing_keys()


def test_unknown_error_code_falls_back_to_the_generic_traditional_sentence(monkeypatch):
    monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, 'zh-Hant')
    i18n.reset_for_tests()
    text = gui_contract.result_text({'error': 'some_unknown_code'})
    assert '執行程式回報異常。' in text
    assert '执行程序报告异常。' not in text
