using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using MFAAvalonia.Configuration;
using MFAAvalonia.Helper;
using MFAAvalonia.Pcr;

/// <summary>
/// The language menu only offers Simplified Chinese and the AI-translated
/// Traditional option; old en-US/ja-JP settings fall back to Simplified and
/// plain (non-$) interface labels are looked up by their source text. The
/// startup language is frozen for PcrText and published to child processes via
/// PI_CLIENT_LANGUAGE, because the GUI's own Python children inherit only the
/// process environment instead of AgentHelper's explicit variable.
/// </summary>
internal static class LanguageOptionChecks
{
    private static int checks;

    private static void Require(bool value, string name)
    {
        if (!value) throw new InvalidOperationException("language:" + name);
        checks++;
    }

    private static object StaticField(Type type, string name) =>
        type.GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static)?.GetValue(null)
        ?? throw new InvalidOperationException("missing field " + name);

    private static FieldInfo Field(Type type, string name) =>
        type.GetField(name, BindingFlags.NonPublic | BindingFlags.Static)
        ?? throw new InvalidOperationException("missing field " + name);

    internal static void Run()
    {
        checks = 0;
        var helper = typeof(LanguageHelper);
        var options = LanguageHelper.SupportedLanguages.Select(language => (language.Key, language.Name)).ToArray();
        Require(options.Length == 2
            && options[0] == ("zh-CN", "简体中文")
            && options[1] == ("zh-Hant", "繁體中文（AI 翻译）"),
            "supported_languages_are_simplified_and_ai_traditional");

        var keys = (string[])StaticField(helper, "SupportedLanguageKeys");
        Require(keys.SequenceEqual(new[] { "zh-CN", "zh-Hant" }), "supported_language_keys");

        var legacy = (IDictionary)StaticField(helper, "LegacyLanguageMappings");
        foreach (var (raw, expected) in new (object Raw, string Expected)[]
        {
            ("zh-CN", "zh-CN"), ("zh-Hant", "zh-Hant"), ("en-US", "zh-CN"), ("ja-JP", "zh-CN"),
            ("en", "zh-CN"), ("ja", "zh-CN"),
            ("zh-TW", "zh-Hant"), ("zh-HK", "zh-Hant"), ("zh-MO", "zh-Hant"), ("zh_Hant", "zh-Hant"),
            ("zh-Hans", "zh-CN"), ("zh-SG", "zh-CN"), ("zh_CN", "zh-CN"),
            (0, "zh-CN"), (1, "zh-Hant"), (2, "zh-CN"), (3, "zh-CN"),
            (0L, "zh-CN"), (1L, "zh-Hant"), (2L, "zh-CN"), (3L, "zh-CN"),
        })
            Require((string)legacy[raw]! == expected, "legacy_mapping_" + raw.GetType().Name + "_" + raw);

        var currentField = Field(helper, "_currentLanguage");
        var savedLanguage = (string)currentField.GetValue(null)!;
        var currentConfig = typeof(ConfigurationManager).GetField("Current", BindingFlags.Public | BindingFlags.Static)!;
        var savedConfig = currentConfig.GetValue(null);
        // The configuration write-back must not touch the real config directory:
        // PersistNormalizedCurrentLanguage -> MFAConfiguration.SetValue writes
        // config.json under AppPaths.ConfigDirectory.
        var appPaths = typeof(AppPaths);
        var configField = Field(appPaths, "_configDirectory");
        var initializedField = Field(appPaths, "_initialized");
        var dataRootField = appPaths.GetField("<DataRoot>k__BackingField", BindingFlags.NonPublic | BindingFlags.Static)!;
        var logsField = Field(appPaths, "_logsDirectory");
        var tempField = Field(appPaths, "_tempDirectory");
        var savedAppPaths = new[]
        {
            configField.GetValue(null), initializedField.GetValue(null), dataRootField.GetValue(null),
            logsField.GetValue(null), tempField.GetValue(null),
        };
        var scratch = Path.Combine(Path.GetTempPath(), "pcr-i18n-language-" + Guid.NewGuid().ToString("N"));
        var previousClientLanguage = Environment.GetEnvironmentVariable("PI_CLIENT_LANGUAGE");
        try
        {
            Directory.CreateDirectory(Path.Combine(scratch, "config"));
            configField.SetValue(null, Path.Combine(scratch, "config"));
            initializedField.SetValue(null, true);
            dataRootField.SetValue(null, scratch);
            logsField.SetValue(null, Path.Combine(scratch, "logs"));
            tempField.SetValue(null, Path.Combine(scratch, "temp"));

            var persist = helper.GetMethod("PersistNormalizedCurrentLanguage", BindingFlags.NonPublic | BindingFlags.Static)!;
            foreach (var (raw, expected) in new (object Raw, string Expected)[]
            {
                ("en-US", "zh-CN"), ("ja-JP", "zh-CN"), ("en", "zh-CN"), ("ja", "zh-CN"),
                ("zh-TW", "zh-Hant"), ("zh-HK", "zh-Hant"), ("zh_Hans", "zh-CN"),
                (2, "zh-CN"), (3, "zh-CN"), (2L, "zh-CN"), (3L, "zh-CN"),
                (1, "zh-Hant"), (1L, "zh-Hant"), ("zh-Hant", "zh-Hant"), ("zh-CN", "zh-CN"), ("xx-YY", "zh-CN"),
            })
            {
                var values = new Dictionary<string, object> { ["CurrentLanguage"] = raw };
                currentConfig.SetValue(null, new MFAConfiguration("Default", "config", values));
                persist.Invoke(null, null);
                Require(Equals(values["CurrentLanguage"], expected), "config_migration_written_" + raw);
                Require((string)currentField.GetValue(null)! == expected, "config_migration_current_" + raw);
            }
            Require(File.Exists(Path.Combine(scratch, "config", "config.json")), "config_migration_stays_in_test_directory");

            // Child processes inherit this variable; the PCR Agent, the
            // calculator and the preflight validator never pass through
            // AgentHelper's explicit PI_CLIENT_LANGUAGE injection.
            var publish = helper.GetMethod("PublishClientLanguage", BindingFlags.NonPublic | BindingFlags.Static)!;
            publish.Invoke(null, new object[] { "zh-Hant" });
            Require(Environment.GetEnvironmentVariable("PI_CLIENT_LANGUAGE") == "zh_hant", "client_language_published_traditional");
            publish.Invoke(null, new object[] { "zh-CN" });
            Require(Environment.GetEnvironmentVariable("PI_CLIENT_LANGUAGE") == "zh_cn", "client_language_published_simplified");

            // PcrText follows the frozen startup language, not the live menu
            // selection: static display fields and XAML snapshots stay coherent
            // with views built before a runtime switch.
            PcrText.ResetForTests();
            var startup = LanguageHelper.StartupLanguage;
            var live = startup == "zh-Hant" ? "zh-CN" : "zh-Hant";
            currentField.SetValue(null, live);
            Require(PcrText.CurrentLanguage == PcrText.NormalizeLanguage(startup), "pcr_text_follows_startup_language");
            currentField.SetValue(null, startup);
            PcrText.ResetForTests();

            // Translatable display names use $messageKey; non-$ names (channel
            // names, user-saved profile names) are shown exactly as stored.
            var langs = (IDictionary)Field(helper, "Langs").GetValue(null)!;
            var previous = langs["zh-Hant"];
            var previousBase = langs["zh-CN"];
            try
            {
                langs["zh-Hant"] = new Dictionary<string, string>
                {
                    ["pcr.interface.option.alpha_modules.label"] = "本次任務（可多選）",
                    ["pcr.test.config"] = "設定",
                };
                langs["zh-CN"] = new Dictionary<string, string>
                {
                    ["pcr.interface.option.alpha_modules.label"] = "本次任务（可多选）",
                    ["pcr.test.config"] = "配置",
                };
                currentField.SetValue(null, "zh-Hant");
                Require(LanguageHelper.GetLocalizedDisplayName("$pcr.interface.option.alpha_modules.label", "fallback")
                    == "本次任務（可多選）", "display_name_source_key_zh_hant");
                Require(LanguageHelper.GetLocalizedDisplayName("渠道服名称", "fallback")
                    == "渠道服名称", "display_name_without_dollar_key_is_kept");
                Require(LanguageHelper.GetLocalizedDisplayName("$pcr.test.config", "fallback") == "設定",
                    "display_name_dollar_key");
                Require(LanguageHelper.GetLocalizedDisplayName("$pcr.test.missing", "fallback") == "fallback",
                    "display_name_missing_dollar_key_uses_fallback");
                currentField.SetValue(null, "zh-CN");
                Require(LanguageHelper.GetLocalizedDisplayName("$pcr.interface.option.alpha_modules.label", "fallback")
                    == "本次任务（可多选）", "display_name_simplified_base_copy");
            }
            finally
            {
                if (previous is null) langs.Remove("zh-Hant");
                else langs["zh-Hant"] = previous;
                if (previousBase is null) langs.Remove("zh-CN");
                else langs["zh-CN"] = previousBase;
            }
        }
        finally
        {
            currentField.SetValue(null, savedLanguage);
            currentConfig.SetValue(null, savedConfig);
            configField.SetValue(null, savedAppPaths[0]);
            initializedField.SetValue(null, savedAppPaths[1]);
            dataRootField.SetValue(null, savedAppPaths[2]);
            logsField.SetValue(null, savedAppPaths[3]);
            tempField.SetValue(null, savedAppPaths[4]);
            Environment.SetEnvironmentVariable("PI_CLIENT_LANGUAGE", previousClientLanguage);
            try { if (Directory.Exists(scratch)) Directory.Delete(scratch, recursive: true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        Console.WriteLine($"PCR language option checks passed: {checks}");
    }
}
