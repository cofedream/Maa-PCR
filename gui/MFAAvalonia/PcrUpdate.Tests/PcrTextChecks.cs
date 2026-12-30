using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using MFAAvalonia.Pcr;

/// <summary>
/// PcrText (the C# side of the i18n module) and its axaml markup extension:
/// messageKey lookup, zh-CN base copy, zh-Hant overrides, fallbacks for missing
/// keys/files/broken JSON, one dictionary load per language, and runtime path wiring.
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
            CheckSimplifiedChinese(repository);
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

    // zh-CN is the base copy; a missing key returns the key and is recorded.
    private static void CheckSimplifiedChinese(string repository)
    {
        PcrText.ResetForTests();
        Dictionary(repository, "zh-CN",
            """
            {
              "pcr.test.daily": "每日任务",
              "pcr.test.count": "共 {0} 项",
              "pcr.test.bad": "坏 {0"
            }
            """);
        PcrText.OverrideDataRepository(repository);
        Require(PcrText.CurrentLanguage == PcrText.SimplifiedChinese, "uninitialized_language_defaults_to_simplified");
        Require(PcrText.T("pcr.test.daily") == "每日任务", "simplified_chinese_uses_base_copy");
        Require(PcrText.T("pcr.test.count", 3) == "共 3 项", "simplified_chinese_formats_base_copy");
        Require(PcrText.T("pcr.test.bad", 1) == "坏 {0", "simplified_chinese_format_failure_keeps_base_text");
        Require(PcrText.T("") == "" && PcrText.T(null!) == "", "empty_key_returns_empty");
        Require(PcrText.DictionaryLoadCount("zh-CN") == 1, "base_dictionary_loaded_once");
        Require(PcrText.MissingKeys.Count == 0, "translated_base_keys_are_not_missing");
        Require(PcrText.T("pcr.test.missing") == "pcr.test.missing", "missing_base_key_returns_key");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.missing" }), "missing_base_key_recorded");
    }

    private static void CheckTraditionalChinese(string repository)
    {
        PcrText.ResetForTests();
        Dictionary(repository, "zh-CN",
            """
            {
              "pcr.test.daily": "每日任务",
              "pcr.test.count": "共 {0} 项",
              "pcr.test.bad": "好 {0}",
              "pcr.test.base_only": "仅简体",
              "pcr.test.extra": "未知 {0}",
              "pcr.test.absent_args": "缺参数 {0} {1}"
            }
            """);
        Dictionary(repository, "zh-Hant",
            """
            {
              "pcr.test.daily": "每日任務",
              "pcr.test.count": "共 {0} 項",
              "pcr.test.bad": "壞 {0",
              "pcr.test.extra": "未知 {0}",
              "pcr.test.absent_args": "缺參數 {0} {1}"
            }
            """);
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.CurrentLanguage == "zh-Hant", "traditional_language_selected");
        Require(PcrText.T("pcr.test.daily") == "每日任務", "traditional_chinese_uses_dictionary");
        Require(PcrText.T("pcr.test.daily") == "每日任務", "traditional_chinese_repeats_consistently");
        Require(PcrText.T("pcr.test.count", 3) == "共 3 項", "translated_template_formats");
        Require(PcrText.T("pcr.test.count") == "共 {0} 項", "template_without_args_is_returned");
        Require(PcrText.T("pcr.test.bad", 3) == "好 3", "malformed_translation_formats_base_copy");
        Require(PcrText.T("pcr.test.extra", 1, 2) == "未知 1", "extra_format_arguments_are_ignored");
        Require(PcrText.T("pcr.test.base_only") == "仅简体", "missing_translation_falls_back_to_base");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.base_only" }), "missing_translation_recorded_once");
        Require(PcrText.BaseText("pcr.test.daily") == "每日任务", "base_text_ignores_current_language");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1 && PcrText.DictionaryLoadCount("zh-CN") == 1,
            "each_dictionary_loaded_once");
        Require(PcrText.DictionaryFailures.Count == 0, "loaded_dictionaries_have_no_failure");
        Require(PcrText.LoadedLanguages.SequenceEqual(new[] { "zh-CN", "zh-Hant" }), "loaded_languages_recorded");
        Require(PcrText.T("pcr.test.nowhere") == "pcr.test.nowhere", "missing_in_both_returns_key");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.base_only", "pcr.test.nowhere" }),
            "missing_in_both_recorded");
    }

    // A missing language file, broken JSON or odd dictionary shapes fall back to zh-CN, then to the key.
    private static void CheckFallbacks(string repository, string root)
    {
        PcrText.ResetForTests();
        Dictionary(repository, "zh-CN", "{\"pcr.test.daily\":\"每日任务\",\"pcr.test.count\":\"共 {0} 项\"}");
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("en-US");
        Require(PcrText.CurrentLanguage == "en-US", "other_language_selected");
        Require(PcrText.T("pcr.test.daily") == "每日任务", "missing_file_falls_back_to_base");
        Require(PcrText.T("pcr.test.count", 2) == "共 2 项", "missing_file_base_formats");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.count", "pcr.test.daily" }), "missing_file_records_keys");
        Require(PcrText.DictionaryFailures.TryGetValue("en-US", out var missingFile) && missingFile == "missing_file",
            "missing_file_failure_recorded");
        Require(PcrText.DictionaryLoadCount("en-US") == 1 && PcrText.DictionaryLoadCount("zh-CN") == 1,
            "missing_file_loaded_once");

        Dictionary(repository, "ja-JP", "{\"pcr.test.daily\": ");
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("ja-JP");
        Require(PcrText.T("pcr.test.daily") == "每日任务", "broken_json_falls_back_to_base");
        Require(PcrText.DictionaryFailures.TryGetValue("ja-JP", out var brokenJson) && brokenJson == "invalid_json",
            "broken_json_failure_recorded");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.daily" }), "broken_json_records_keys");

        // A non-object document or a non-string entry is not a crash.
        var odd = Path.Combine(root, "odd-repository");
        Dictionary(odd, "zh-CN", "{\"pcr.test.daily\":\"每日任务\"}");
        Dictionary(odd, "zh-Hant", "[\"pcr.test.daily\"]");
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(odd);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.T("pcr.test.daily") == "每日任务", "non_object_dictionary_falls_back_to_base");
        Require(PcrText.DictionaryFailures.TryGetValue("zh-Hant", out var invalidDictionary) && invalidDictionary == "invalid_dictionary",
            "non_object_dictionary_failure_recorded");

        var nested = Path.Combine(root, "nested-repository");
        Dictionary(nested, "zh-CN",
            "{\"pcr.test.daily\":\"每日任务\",\"pcr.test.meta\":\"元数据\",\"pcr.test.number\":\"数字\"}");
        Dictionary(nested, "zh-Hant",
            "{\"pcr.test.daily\":\"每日任務\",\"pcr.test.meta\":{\"languages\":\"zh-Hant\"},\"pcr.test.number\":5}");
        PcrText.ResetForTests();
        PcrText.OverrideDataRepository(nested);
        PcrText.OverrideLanguage("zh-Hant");
        Require(PcrText.T("pcr.test.daily") == "每日任務", "flat_strings_kept_beside_nested_values");
        Require(PcrText.T("pcr.test.meta") == "元数据", "nested_value_falls_back_to_base");
        Require(PcrText.T("pcr.test.number") == "数字", "non_string_value_falls_back_to_base");
        Require(PcrText.DictionaryFailures.Count == 0, "nested_value_is_not_a_failure");
        Require(PcrText.MissingKeys.SequenceEqual(new[] { "pcr.test.meta", "pcr.test.number" }),
            "nested_values_record_missing_keys");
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
        Dictionary(repository, "zh-CN", "{\"pcr.test.daily\":\"每日任务\"}");
        Dictionary(repository, "zh-Hant", "{\"pcr.test.daily\":\"每日任務\"}");
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        var rows = new string[8][];
        Parallel.For(0, rows.Length, index =>
        {
            rows[index] = Enumerable.Range(0, 100).Select(_ => PcrText.T("pcr.test.daily")).ToArray();
        });
        Require(rows.All(row => row.All(text => text == "每日任務")), "concurrent_lookups_translate");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1 && PcrText.DictionaryLoadCount("zh-CN") == 1,
            "concurrent_lookups_load_each_dictionary_once");

        // A different repository root loads its own dictionary instead of reusing the old one.
        var repository2 = Path.Combine(Path.GetDirectoryName(repository)!, "repository-second");
        Dictionary(repository2, "zh-CN", "{\"pcr.test.daily\":\"每日任务\"}");
        Dictionary(repository2, "zh-Hant", "{\"pcr.test.daily\":\"每日任務（二）\"}");
        PcrText.OverrideDataRepository(repository2);
        Require(PcrText.T("pcr.test.daily") == "每日任務（二）", "repository_override_uses_its_own_dictionary");
        Require(PcrText.DictionaryLoadCount("zh-Hant") == 1 && PcrText.DictionaryLoadCount("zh-CN") == 1,
            "repository_override_loads_each_dictionary_once");
    }

    private static void CheckMarkupExtension(string repository)
    {
        PcrText.ResetForTests();
        Dictionary(repository, "zh-CN", "{\"pcr.test.daily\":\"每日任务\",\"pcr.test.count\":\"共 {0} 项\"}");
        Dictionary(repository, "zh-Hant", "{\"pcr.test.daily\":\"每日任務\",\"pcr.test.count\":\"共 {0} 項\"}");
        PcrText.OverrideDataRepository(repository);
        PcrText.OverrideLanguage("zh-Hant");
        Require((string)new PcrTextExtension("pcr.test.daily").ProvideValue(null!) == "每日任務",
            "markup_extension_translates_key");
        Require((string)new TExtension("pcr.test.daily").ProvideValue(null!) == "每日任務",
            "markup_extension_t_alias_translates_key");
        var withArgument = new TExtension("pcr.test.count") { Argument = 3 };
        Require((string)withArgument.ProvideValue(null!) == "共 3 項", "markup_extension_formats_argument");
        var propertyKey = new PcrTextExtension { Key = "pcr.test.daily" };
        Require((string)propertyKey.ProvideValue(null!) == "每日任務", "markup_extension_key_property");
        PcrText.OverrideLanguage("zh-CN");
        Require((string)new TExtension("pcr.test.daily").ProvideValue(null!) == "每日任务",
            "markup_extension_uses_base_copy_in_simplified_chinese");
    }

    // Without an override the dictionary root comes from PcrRuntimePaths.ResolveDataRepository.
    private static void CheckRuntimePathWiring(string repository)
    {
        Dictionary(repository, "zh-CN", "{\"pcr.test.daily\":\"每日任务\"}");
        Dictionary(repository, "zh-Hant", "{\"pcr.test.daily\":\"每日任務\"}");
        var binding = Path.Combine(AppContext.BaseDirectory, "pcr-repository.txt");
        if (Directory.Exists(binding)) throw new InvalidOperationException("i18n:repository_binding_fixture_is_directory");
        var saved = File.Exists(binding) ? File.ReadAllBytes(binding) : null;
        try
        {
            File.WriteAllText(binding, repository);
            PcrText.ResetForTests();
            PcrText.OverrideLanguage("zh-Hant");
            Require(PcrText.DictionaryPath("zh-CN") == Path.GetFullPath(Path.Combine(repository, "assets", "i18n", "zh-CN.json")),
                "base_dictionary_path_uses_runtime_repository");
            Require(PcrText.DictionaryPath("zh-Hant") == Path.GetFullPath(Path.Combine(repository, "assets", "i18n", "zh-Hant.json")),
                "traditional_dictionary_path_uses_runtime_repository");
            Require(PcrText.T("pcr.test.daily") == "每日任務", "default_repository_resolved_from_runtime_paths");
            Require(PcrText.DictionaryLoadCount("zh-Hant") == 1 && PcrText.DictionaryLoadCount("zh-CN") == 1,
                "default_repository_dictionaries_loaded_once");
        }
        finally
        {
            PcrText.ResetForTests();
            if (saved is null) File.Delete(binding);
            else File.WriteAllBytes(binding, saved);
        }
    }
}
