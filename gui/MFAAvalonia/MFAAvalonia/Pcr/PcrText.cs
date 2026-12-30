using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

/// <summary>
/// 界面文案翻译：原文是简体中文，其它语言查 <c>assets/i18n/&lt;language&gt;.json</c>
/// （扁平 <c>{"简体原文":"繁體译文"}</c>）。翻译只是展示层：缺键、缺文件、坏 JSON
/// 都回退原文并记录诊断，<see cref="T"/> 绝不抛异常。
/// </summary>
public static class PcrText
{
    public const string SimplifiedChinese = "zh-CN";
    public const string TraditionalChinese = "zh-Hant";

    private static readonly IReadOnlyDictionary<string, string> Empty = new Dictionary<string, string>(StringComparer.Ordinal);
    private static readonly ConcurrentDictionary<string, Lazy<IReadOnlyDictionary<string, string>>> Dictionaries = new(StringComparer.Ordinal);
    private static readonly ConcurrentDictionary<string, int> DictionaryLoads = new(StringComparer.Ordinal);
    private static readonly ConcurrentDictionary<string, string> Failures = new(StringComparer.Ordinal);
    private static readonly ConcurrentDictionary<string, byte> Loaded = new(StringComparer.Ordinal);
    private static readonly ConcurrentDictionary<string, ConcurrentDictionary<string, byte>> Missing = new(StringComparer.Ordinal);
    private static volatile string? languageOverride;
    private static volatile string? repositoryOverride;
    private static volatile string? resolvedRepository;

    /// <summary>当前生效的语言（规范化后）；未初始化、缺失或未知值按简体中文。</summary>
    public static string CurrentLanguage => NormalizeLanguage(RawLanguage());

    /// <summary>每种语言下没有译文的原文键（记录用，可读快照）。</summary>
    public static IReadOnlyDictionary<string, IReadOnlyList<string>> MissingKeysByLanguage
    {
        get
        {
            var snapshot = new Dictionary<string, IReadOnlyList<string>>(StringComparer.Ordinal);
            foreach (var pair in Missing) snapshot[pair.Key] = SortedKeys(pair.Value);
            return snapshot;
        }
    }

    /// <summary>当前进程记录到的全部缺失原文键（去重、排序）。</summary>
    public static IReadOnlyList<string> MissingKeys =>
        MissingKeysByLanguage.Values.SelectMany(keys => keys)
            .Distinct(StringComparer.Ordinal)
            .OrderBy(key => key, StringComparer.Ordinal)
            .ToArray();

    /// <summary>词表加载失败的语言与原因：missing_file／read_error／invalid_json／invalid_dictionary。</summary>
    public static IReadOnlyDictionary<string, string> DictionaryFailures =>
        Failures.ToDictionary(pair => pair.Key, pair => pair.Value, StringComparer.Ordinal);

    /// <summary>已尝试加载词表的语言（按语言只加载一次）。</summary>
    public static IReadOnlyList<string> LoadedLanguages =>
        Loaded.Keys.OrderBy(language => language, StringComparer.Ordinal).ToArray();

    /// <summary>某语言词表实际从磁盘读取的次数；同一语言应为 1 或 0。</summary>
    public static int DictionaryLoadCount(string language) =>
        DictionaryLoads.TryGetValue(NormalizeLanguage(language), out var count) ? count : 0;

    /// <summary>某语言词表的完整路径（诊断用）。</summary>
    public static string DictionaryPath(string language) =>
        Path.Combine(Repository(), "assets", "i18n", NormalizeLanguage(language) + ".json");

    /// <summary>
    /// 翻译原文并填入 <c>{0}</c> 占位符。简体中文直接返回原文；其它语言查词表，
    /// 缺键／缺文件／坏 JSON 回退原文并记录；格式化失败回退模板原样。
    /// </summary>
    public static string T(string source, params object?[] args)
    {
        if (string.IsNullOrEmpty(source)) return source ?? string.Empty;
        string template;
        try { template = Translate(source); }
        catch { template = source; }
        return Format(template, args);
    }

    /// <summary>把语言代码规范化为词表使用的写法；未知值按简体中文。</summary>
    public static string NormalizeLanguage(string? language)
    {
        if (string.IsNullOrWhiteSpace(language)) return SimplifiedChinese;
        var normalized = language.Trim().Replace('_', '-').ToLowerInvariant();
        return normalized switch
        {
            "zh-cn" or "zh-hans" or "zh-sg" => SimplifiedChinese,
            "zh-hant" or "zh-tw" or "zh-hk" or "zh-mo" => TraditionalChinese,
            "en" or "en-us" or "en-gb" => "en-US",
            "ja" or "ja-jp" => "ja-JP",
            _ => SimplifiedChinese,
        };
    }

    /// <summary>测试注入：强制语言；null 恢复读取 <see cref="LanguageHelper.CurrentLanguage"/>。</summary>
    public static void OverrideLanguage(string? language) =>
        languageOverride = string.IsNullOrWhiteSpace(language) ? null : language;

    /// <summary>测试注入：数据仓库根目录（其下的 assets/i18n 为词表）；null 恢复 PcrRuntimePaths。</summary>
    public static void OverrideDataRepository(string? repository)
    {
        repositoryOverride = string.IsNullOrWhiteSpace(repository) ? null : repository;
        ClearDictionaries();
    }

    /// <summary>清掉语言覆盖、仓库覆盖、缓存词表与全部诊断记录。</summary>
    public static void ResetForTests()
    {
        languageOverride = null;
        repositoryOverride = null;
        resolvedRepository = null;
        ClearDictionaries();
        Missing.Clear();
    }

    private static void ClearDictionaries()
    {
        Dictionaries.Clear();
        DictionaryLoads.Clear();
        Failures.Clear();
        Loaded.Clear();
    }

    private static string Translate(string source)
    {
        var language = CurrentLanguage;
        if (language == SimplifiedChinese) return source;
        var entries = Entries(language);
        if (entries.TryGetValue(source, out var translated) && !string.IsNullOrEmpty(translated))
            return translated;
        RecordMissing(language, source);
        return source;
    }

    private static IReadOnlyDictionary<string, string> Entries(string language)
    {
        var repository = Repository();
        // The cache key carries the repository so a test override can never see a
        // dictionary loaded from another root; the lazy value loads the file once.
        var cacheKey = language + "\n" + repository;
        var lazy = Dictionaries.GetOrAdd(cacheKey,
            _ => new Lazy<IReadOnlyDictionary<string, string>>(
                () => Load(language, repository), LazyThreadSafetyMode.ExecutionAndPublication));
        return lazy.Value;
    }

    private static IReadOnlyDictionary<string, string> Load(string language, string repository)
    {
        DictionaryLoads.AddOrUpdate(language, 1, (_, count) => count + 1);
        Loaded[language] = 0;
        var path = Path.Combine(repository, "assets", "i18n", language + ".json");
        try
        {
            if (!File.Exists(path))
            {
                Failures[language] = "missing_file";
                return Empty;
            }
            // File.ReadAllText strips a UTF-8 BOM; the document must be a flat string map.
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            if (document.RootElement.ValueKind != JsonValueKind.Object)
            {
                Failures[language] = "invalid_dictionary";
                return Empty;
            }
            var entries = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var property in document.RootElement.EnumerateObject())
            {
                // A nested/metadata value is a missing translation, not a broken file.
                if (property.Value.ValueKind != JsonValueKind.String) continue;
                entries[property.Name] = property.Value.GetString() ?? string.Empty;
            }
            return entries;
        }
        catch (JsonException)
        {
            Failures[language] = "invalid_json";
            return Empty;
        }
        catch (Exception)
        {
            Failures[language] = "read_error";
            return Empty;
        }
    }

    private static string Repository()
    {
        var overridden = repositoryOverride;
        if (!string.IsNullOrWhiteSpace(overridden)) return overridden!;
        var cached = resolvedRepository;
        if (!string.IsNullOrEmpty(cached)) return cached!;
        string resolved;
        try { resolved = PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory); }
        catch { resolved = AppContext.BaseDirectory; }
        if (string.IsNullOrWhiteSpace(resolved)) resolved = AppContext.BaseDirectory;
        resolvedRepository = resolved;
        return resolved;
    }

    private static string RawLanguage()
    {
        var overridden = languageOverride;
        if (!string.IsNullOrWhiteSpace(overridden)) return overridden!;
        // 启动时冻结的语言：运行期切换语言后，已快照的静态字段、XAML 与新建控件
        // 必须仍用同一语言，否则数据/显示会混用两种语言（重启后统一生效）。
        try { return LanguageHelper.StartupLanguage ?? string.Empty; }
        catch { return string.Empty; }
    }

    private static string Format(string template, object?[]? args)
    {
        if (args is not { Length: > 0 }) return template;
        try { return string.Format(CultureInfo.CurrentCulture, template, args); }
        catch { return template; }
    }

    private static void RecordMissing(string language, string source)
    {
        var keys = Missing.GetOrAdd(language, _ => new ConcurrentDictionary<string, byte>(StringComparer.Ordinal));
        keys.TryAdd(source, 0);
    }

    private static IReadOnlyList<string> SortedKeys(ConcurrentDictionary<string, byte> keys) =>
        keys.Keys.OrderBy(key => key, StringComparer.Ordinal).ToArray();
}
