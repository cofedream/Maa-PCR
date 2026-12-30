using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using MFAAvalonia.Pcr;

/// <summary>
/// PcrText (the C# side of the i18n module) and its axaml markup extension:
/// translations, placeholders, fallbacks for missing keys/files/broken JSON,
/// one dictionary load per language, and the runtime path wiring.
/// </summary>
internal static class PcrTextChecks
{
    private static int checks;

    private static void Require(bool value, string name)
    {
        if (!value) throw new InvalidOperationException("i18n:" + name);
        checks++;
    }

    private static string Dictionary(string repository, string language, string json)
    {
        var path = Path.Combine(repository, "assets", "i18n", language + ".json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, json);
        return path;
    }

    internal static void Run(string directory)
    {
        var root = Path.Combine(directory, "i18n-" + Guid.NewGuid().ToString("N"));
        var repository = Path.Combine(root, "repository");
        Directory.CreateDirectory(repository);
        checks = 0;
        try
        {
            CheckSimplifiedChinese();
            CheckTraditionalChinese(repository);
            CheckFallbacks(repository, root);
            CheckLanguageResolution();
            CheckDictionaryLoadsOnce(repository);
            CheckMarkupExtension(repository);
            CheckRuntimePathWiring(repository);
        }
        finally
        {
            PcrText.ResetForTests();
        }
        Console.WriteLine($"PCR i18n checks passed: {checks}");
    }

    // Simplified Chinese is the authored language: never touched the dictionary.
    private static void CheckSimplifiedChinese()
    {
        PcrText.ResetForTests();
        Require(PcrText.CurrentLanguage == PcrText.SimplifiedChinese, "uninitialized_language_defaults_to_simplified");
        Require(PcrText.T("每日任务") == "每日任务", "simplified_chinese_returns_source");
        Require(PcrText.T("共 {0} 项", 3) == "共 3 项", "simplified_chinese_formats_source");
        Require(PcrText.T("坏 {0", 1) == "坏 {0", "simplified_chinese_format_failure_keeps_template");
        Require(PcrText.T("") == "" && PcrText.T(null!) == "", "empty_source_returns_empty");
        Require(PcrText.DictionaryLoadCount("zh-CN") == 0, "simplified_chinese_never_loads_dictionary");

        // A zh-CN.json in the repository must never be consulted.
        var repository = Path.Combine(Path.GetTempPath(), "pcr-i18n-zh-cn-" + Guid.NewGuid().ToString("N"));
        try
        {
            Dictionary(repository, "zh-CN", "{\"每日任务\":\"不应读取\"}");
            PcrText.OverrideDataRepository(repository);
            Require(PcrText.T("每日任务") == "每日任务", "simplified_chinese_ignores_dictionary");
            Require(PcrText.DictionaryLoadCount("zh-CN") == 0, "simplified_chinese_dictionary_not_loaded");
            Require(PcrText.MissingKeys.Count == 0, "simplified_chinese_records_no_missing_key");
        }
        finally
        {
            PcrText.ResetForTests();
        }
    }

    private static void CheckTraditionalChinese(string repository)
    {
        PcrText.ResetForTests();
        Dictionary(repository, "zh-Hant",
            """
            {
              "每日任务": "每日任務",
              "共 {0} 项": "共 {0} 項",
              "缺参数 {0} {1}": "缺參數 {0} {1}",
              "未知 {0}": "未知 {0}"
            }
            """);
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.CurrentLanguage == "zh-Hant", "traditional_language_selected");
        Require(PcrText.T("每日任务") == "每日任務", "traditional_chinese_uses_dictionary");
        Require(PcrText.T("每日任务") == "每日任務", "traditional_chinese_repeats_consistently");
        Require(PcrText.T("共 {0} 项", 3) == "共 3 項", "translated_template_formats");
        Require(PcrText.T("共 {0} 项") == "共 {0} 項", "template_without_args_is_returned");
        Require(PcrText.T("缺参数 {0} {1}", 1) == "缺參數 {0} {1}", "format_failure_keeps_template");
        Require(PcrText.T("未知 {0}", 1, 2) == "未知 1", "extra_format_arguments_are_ignored");
        Require(PcrText.MissingKeys.Count == 0, "translated_keys_are_not_missing");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1, "dictionary_loaded_once");
        Require(PcrText.DictionaryFailures.Count == 0, "loaded_dictionary_has_no_failure");
        Require(PcrText.LoadedLanguages.SequenceEqual(new[] { "zh-Hant" }), "loaded_languages_recorded");

        // Missing keys fall back to the source and are recorded once per language.
        Require(PcrText.T("不存在 {0}", 2) == "不存在 2", "missing_translation_formats_source");
        Require(PcrText.T("不存在 {0}", 2) == "不存在 2", "missing_translation_keeps_source");
        Require(PcrText.T("完全缺失") == "完全缺失", "missing_translation_returns_source");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "不存在 {0}", "完全缺失" }),
            "missing_keys_recorded_once_and_sorted");
        Require(PcrText.MissingKeysByLanguage.TryGetValue("zh-Hant", out var missing)
            && missing.Contains("完全缺失"), "missing_keys_by_language");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1, "missing_keys_do_not_reload_dictionary");
    }

    // Missing file, broken JSON and odd dictionary shapes keep the source text.
    private static void CheckFallbacks(string repository, string root)
    {
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("en-US");
        Require(PcrText.CurrentLanguage == "en-US", "other_language_selected");
        Require(PcrText.T("每日任务") == "每日任务", "missing_file_falls_back_to_source");
        Require(PcrText.T("每日任务") == "每日任务", "missing_file_falls_back_repeatedly");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "每日任务" }), "missing_file_records_key");
        Require(PcrText.DictionaryFailures.TryGetValue("en-US", out var missingFile)
            && missingFile == "missing_file", "missing_file_failure_recorded");
        Require(PcrText.DictionaryLoadCount("en-US") == 1, "missing_file_loaded_once");

        Dictionary(repository, "ja-JP", "{\"每日任务\": ");
        PcrText.OverrideLanguage("ja-JP");
        Require(PcrText.T("每日任务") == "每日任务", "broken_json_falls_back_to_source");
        Require(PcrText.T("共 {0} 项", 2) == "共 2 项", "broken_json_still_formats_source");
        Require(PcrText.DictionaryFailures.TryGetValue("ja-JP", out var brokenJson)
            && brokenJson == "invalid_json", "broken_json_failure_recorded");
        Require(PcrText.MissingKeysByLanguage.TryGetValue("ja-JP", out var brokenKeys)
            && brokenKeys.Contains("每日任务") && brokenKeys.Contains("共 {0} 项"),
            "broken_json_records_keys");
        Require(PcrText.DictionaryLoadCount("ja-JP") == 1, "broken_json_loaded_once");

        // A non-object document or a non-string entry is not a crash.
        var odd = Path.Combine(root, "odd-repository");
        Dictionary(odd, "zh-Hant", "[\"每日任务\"]");
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(odd);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.T("每日任务") == "每日任务", "non_object_dictionary_falls_back");
        Require(PcrText.DictionaryFailures.TryGetValue("zh-Hant", out var invalidDictionary)
            && invalidDictionary == "invalid_dictionary", "non_object_dictionary_failure_recorded");

        var nested = Path.Combine(root, "nested-repository");
        Dictionary(nested, "zh-Hant",
            "{\"每日任务\":\"每日任務\",\"元数据\":{\"languages\":\"zh-Hant\"},\"数字\":5}");
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(nested);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.T("每日任务") == "每日任務", "flat_strings_kept_beside_nested_values");
        Require(PcrText.T("元数据") == "元数据", "nested_value_ignored");
        Require(PcrText.T("数字") == "数字", "non_string_value_ignored");
        Require(PcrText.DictionaryFailures.Count == 0, "nested_value_is_not_a_failure");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "元数据", "数字" }), "nested_values_record_missing_keys");
    }

    private static void CheckLanguageResolution()
    {
        PcrText.ResetForTests();
        PcrText.OverrideLanguage("zh_TW");
        Require(PcrText.CurrentLanguage == "zh-Hant", "language_alias_zh_tw_is_traditional");
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.CurrentLanguage == "zh-Hant", "language_code_is_stable");
        PcrText.OverrideLanguage("en_gb");
        Require(PcrText.CurrentLanguage == "en-US", "language_alias_is_normalized");
        PcrText.OverrideLanguage("xx-YY");
        Require(PcrText.CurrentLanguage == "zh-CN", "unknown_language_defaults_to_simplified");
        Require(PcrText.T("原文") == "原文", "unknown_language_returns_source");
        Require(PcrText.DictionaryLoadCount("zh-CN") == 0, "unknown_language_never_loads_dictionary");
        PcrText.OverrideLanguage(null);
        // The language is frozen at startup: switching the menu item must not
        // change already-built Pcr views, static display fields or XAML text.
        Require(PcrText.CurrentLanguage == PcrText.NormalizeLanguage(MFAAvalonia.Helper.LanguageHelper.StartupLanguage),
            "clearing_the_override_reads_the_startup_language");
    }

    // One dictionary read per language, even from many threads at once.
    private static void CheckDictionaryLoadsOnce(string repository)
    {
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        var rows = new string[8][];
        Parallel.For(0, rows.Length, index =>
        {
            rows[index] = Enumerable.Range(0, 100).Select(_ => PcrText.T("每日任务")).ToArray();
        });
        Require(rows.All(row => row.All(text => text == "每日任務")), "concurrent_lookups_translate");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1, "concurrent_lookups_load_dictionary_once");
        Require(PcrText.LoadedLanguages.SequenceEqual(new[] { "zh-Hant" }), "single_language_loaded_once");

        // A different repository root loads its own dictionary instead of reusing the old one.
        var repository2 = Path.Combine(Path.GetDirectoryName(repository)!, "repository-second");
        Dictionary(repository2, "zh-Hant", "{\"每日任务\":\"每日任務（二）\"}");
        PcrText.OverrideDataRepository(repository2);
        Require(PcrText.T("每日任务") == "每日任務（二）", "repository_override_uses_its_own_dictionary");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1, "repository_override_loads_once");
    }

    private static void CheckMarkupExtension(string repository)
    {
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        Require((string)new PcrTextExtension("每日任务").ProvideValue(null!) == "每日任務",
            "markup_extension_translates_source");
        Require((string)new TExtension("每日任务").ProvideValue(null!) == "每日任務",
            "markup_extension_t_alias_translates_source");
        var withArgument = new TExtension("共 {0} 项") { Argument = 3 };
        Require((string)withArgument.ProvideValue(null!) == "共 3 項", "markup_extension_formats_argument");
        var propertySource = new PcrTextExtension { Source = "每日任务" };
        Require((string)propertySource.ProvideValue(null!) == "每日任務", "markup_extension_source_property");
        PcrText.OverrideLanguage("zh-CN");
        Require((string)new TExtension("每日任务").ProvideValue(null!) == "每日任务",
            "markup_extension_keeps_source_in_simplified_chinese");
    }

    // Without an override the dictionary root comes from PcrRuntimePaths.ResolveDataRepository.
    private static void CheckRuntimePathWiring(string repository)
    {
        var binding = Path.Combine(AppContext.BaseDirectory, "pcr-repository.txt");
        if (Directory.Exists(binding)) throw new InvalidOperationException("i18n:repository_binding_fixture_is_directory");
        var saved = File.Exists(binding) ? File.ReadAllBytes(binding) : null;
        try
        {
            File.WriteAllText(binding, repository);
            PcrText.ResetForTests();
            PcrText.OverrideLanguage("zh-Hant");
            Require(PcrText.DictionaryPath("zh-Hant") == Path.GetFullPath(Path.Combine(repository, "assets", "i18n", "zh-Hant.json")),
                "dictionary_path_uses_runtime_repository");
            Require(PcrText.T("每日任务") == "每日任務", "default_repository_resolved_from_runtime_paths");
            Require(PcrText.DictionaryLoadCount("zh-Hant") == 1, "default_repository_dictionary_loaded_once");
        }
        finally
        {
            PcrText.ResetForTests();
            if (saved is null) File.Delete(binding);
            else File.WriteAllBytes(binding, saved);
        }
    }
}
