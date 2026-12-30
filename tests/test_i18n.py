"""The i18n module keeps Simplified-Chinese source text whenever a translation or
dictionary is unavailable, records the gap for diagnosis, and never raises."""
import json
from pathlib import Path
import threading

import pytest

from pcr_maa import i18n

REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, raising=False)
    i18n.reset_for_tests()
    yield
    i18n.reset_for_tests()


def dictionary(root, language, entries):
    """Write a flat dictionary and point the lookup at this synthetic root."""
    path = root / 'assets' / 'i18n' / (language + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False), encoding='utf-8')
    i18n.set_dictionary_root(root)
    return path


def test_simplified_chinese_returns_the_authored_source(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': '每日任務'})
    dictionary(tmp_path, 'zh-CN', {'每日任务': '不应读取'})
    i18n.set_language('zh-CN')
    assert i18n.t('每日任务') == '每日任务'
    assert i18n.t('每日任务') == '每日任务'
    assert i18n.load_count('zh-CN') == 0
    assert i18n.missing_keys() == []


def test_traditional_chinese_uses_the_dictionary(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': '每日任務'})
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任務'
    assert i18n.t('每日任务') == '每日任務'
    assert i18n.missing_keys() == []
    assert i18n.load_count('zh-Hant') == 1


@pytest.mark.parametrize('value', ['zh_hant', 'zh-Hant', 'zh-hant', 'zh_tw', 'ZH_TW', 'zh-hk'])
def test_traditional_environment_codes(monkeypatch, value):
    monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, value)
    assert i18n.current_language() == 'zh-Hant'


@pytest.mark.parametrize('value', ['zh_cn', 'zh-CN', 'zh-hans', 'zh_sg'])
def test_simplified_environment_codes(monkeypatch, value):
    monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, value)
    assert i18n.current_language() == 'zh-CN'


@pytest.mark.parametrize('value', [None, '', '  ', 'en_us', 'en-US', 'ja_jp', 'fr-FR', 'xx'])
def test_missing_or_unknown_environment_means_simplified(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, value)
    assert i18n.current_language() == 'zh-CN'


def test_placeholders_use_the_translated_template(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {
        '共 {0} 项': '共 {0} 項', '第 {0} 页／共 {1} 页': '第 {0} 頁／共 {1} 頁'})
    i18n.set_language('zh-Hant')
    assert i18n.t('共 {0} 项', 3) == '共 3 項'
    assert i18n.t('第 {0} 页／共 {1} 页', 2, 5) == '第 2 頁／共 5 頁'
    i18n.set_language('zh-CN')
    assert i18n.t('共 {0} 项', 3) == '共 3 项'


def test_placeholder_without_args_keeps_the_template(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'共 {0} 项': '共 {0} 項'})
    i18n.set_language('zh-Hant')
    assert i18n.t('共 {0} 项') == '共 {0} 項'


def test_format_failure_falls_back_to_the_source(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'缺参数 {0} {1}': '缺參數 {0} {1}', '未知 {0}': '未知 {0}'})
    i18n.set_language('zh-Hant')
    assert i18n.t('缺参数 {0} {1}', 1) == '缺参数 {0} {1}'
    assert i18n.t('未知 {0}', 1, 2) == '未知 1'
    assert i18n.t('{0} 与 {1}', object()) == '{0} 与 {1}'


def test_missing_translation_falls_back_and_is_recorded(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'存在': '存在（繁）'})
    i18n.set_language('zh-Hant')
    assert i18n.t('不存在 {0}', 2) == '不存在 2'
    assert i18n.t('不存在 {0}', 2) == '不存在 2'
    assert i18n.missing_keys() == ['不存在 {0}']
    assert i18n.missing_keys('zh-CN') == []
    assert i18n.t('存在') == '存在（繁）'
    assert i18n.missing_keys() == ['不存在 {0}']


def test_empty_translation_is_a_missing_key(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': ''})
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任务'
    assert i18n.missing_keys() == ['每日任务']


def test_missing_dictionary_file_keeps_the_source(tmp_path):
    i18n.set_dictionary_root(tmp_path)
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任务'
    assert i18n.t('共 {0} 项', 3) == '共 3 项'
    assert i18n.missing_keys() == ['共 {0} 项', '每日任务']
    assert i18n.load_failure('zh-Hant') == 'missing_file'
    assert i18n.load_count('zh-Hant') == 1


@pytest.mark.parametrize('content, failure', [
    ('{"每日任务": "每日任務"', 'invalid_json'),
    ('', 'invalid_json'),
    ('[]', 'invalid_dictionary'),
    ('"文本"', 'invalid_dictionary'),
])
def test_broken_dictionary_never_raises(tmp_path, content, failure):
    path = tmp_path / 'assets' / 'i18n' / 'zh-Hant.json'
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding='utf-8')
    i18n.set_dictionary_root(tmp_path)
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任务'
    assert i18n.t('{0} 项', 2) == '2 项'
    assert i18n.load_failure('zh-Hant') == failure
    assert i18n.missing_keys() == ['{0} 项', '每日任务']


def test_nested_dictionary_values_are_skipped_not_fatal(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {
        '每日任务': '每日任務', '元数据': {'languages': 'zh-Hant'}, '数字': 5})
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任務'
    assert i18n.t('元数据') == '元数据'
    assert i18n.t('数字') == '数字'
    assert i18n.load_failure('zh-Hant') is None
    assert i18n.missing_keys() == ['元数据', '数字']


def test_dictionary_is_loaded_once_per_language(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每': '每'})
    i18n.set_language('zh-Hant')
    for _ in range(50):
        assert i18n.t('每') == '每'
        assert i18n.t('缺') == '缺'
    assert i18n.load_count('zh-Hant') == 1


def test_concurrent_lookups_load_once(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': '每日任務'})
    i18n.set_language('zh-Hant')
    results = []

    def lookup():
        results.extend(i18n.t('每日任务') for _ in range(200))

    threads = [threading.Thread(target=lookup) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == ['每日任務'] * 1600
    assert i18n.load_count('zh-Hant') == 1


def test_set_language_overrides_the_environment(monkeypatch):
    monkeypatch.setenv(i18n.LANGUAGE_ENVIRONMENT_VARIABLE, 'zh_hant')
    assert i18n.current_language() == 'zh-Hant'
    assert i18n.set_language('zh-CN') == 'zh-CN'
    assert i18n.current_language() == 'zh-CN'
    assert i18n.set_language('zh-TW') == 'zh-Hant'
    assert i18n.set_language(None) == 'zh-Hant'


def test_default_dictionary_path_is_the_repository_assets():
    assert i18n.dictionary_path('zh-Hant') == REPOSITORY / 'assets' / 'i18n' / 'zh-Hant.json'
    assert i18n.dictionary_path() == REPOSITORY / 'assets' / 'i18n' / 'zh-CN.json'


def test_reset_for_tests_clears_override_and_diagnostics(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': '每日任務'})
    i18n.set_language('zh-Hant')
    assert i18n.t('每日任务') == '每日任務'
    assert i18n.t('缺') == '缺'
    i18n.reset_for_tests()
    assert i18n.current_language() == 'zh-CN'
    assert i18n.missing_keys() == []
    assert i18n.load_count('zh-Hant') == 0
    assert i18n.dictionary_path('zh-Hant') == REPOSITORY / 'assets' / 'i18n' / 'zh-Hant.json'


def test_odd_sources_do_not_raise(tmp_path):
    dictionary(tmp_path, 'zh-Hant', {'每日任务': '每日任務'})
    i18n.set_language('zh-Hant')
    assert i18n.t('') == ''
    assert i18n.t(None) == ''


def test_repository_dictionaries_are_flat_string_maps():
    root = REPOSITORY / 'assets' / 'i18n'
    files = sorted(root.glob('*.json'))
    assert root / 'zh-Hant.json' in files
    for path in files:
        document = json.loads(path.read_text(encoding='utf-8-sig'))
        assert isinstance(document, dict), path.name
        for key, value in document.items():
            assert isinstance(key, str) and key.strip(), path.name
            assert isinstance(value, str) and value.strip(), path.name
