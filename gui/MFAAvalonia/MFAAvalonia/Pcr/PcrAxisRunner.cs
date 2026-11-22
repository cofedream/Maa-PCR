using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using MFAAvalonia.Helper;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// The axis runner is a fourth fixed profile. This file owns its saved data and the
// canonical execution request built from it; the request is data only and grants
// nothing. IconPath, SearchAreaWidth, Attribute and Playable are presentation/ordering
// facts: icons come from the packed roster, the normal-attack distance and the
// playable-character list from the locally validated CN master database, and the
// element from the packed guide snapshot. Validation and saving stay keyed on
// UnitId and the roster hash.
public sealed record PcrAxisUnit(int UnitId, string Name, string DisplayName, string SearchText, string? IconPath,
    int SearchAreaWidth, int Attribute, bool Playable)
{
    public override string ToString() => DisplayName;
}

public sealed class PcrAxisCatalog
{
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private readonly Dictionary<int, PcrAxisUnit> byId;
    private PcrAxisCatalog(IReadOnlyList<PcrAxisUnit> units, string sourceSha256, string? unitFactsError,
        IReadOnlyDictionary<int, string> attributeNames)
    {
        Units = units; SourceSha256 = sourceSha256; UnitFactsError = unitFactsError;
        AttributeNames = attributeNames;
        byId = units.ToDictionary(unit => unit.UnitId);
    }
    public IReadOnlyList<PcrAxisUnit> Units { get; }
    public string SourceSha256 { get; }
    // Normal-attack distances are only needed to sort the team; a missing or
    // damaged local game database must never block the axis configuration.
    public string? UnitFactsError { get; }
    public bool HasUnitFacts => Units.Any(unit => unit.SearchAreaWidth > 0);
    // 1=火 2=水 3=风 4=光 5=暗, from the packed guide account-progress snapshot.
    public IReadOnlyDictionary<int, string> AttributeNames { get; }
    public bool HasAttributes => AttributeNames.Count > 0;
    public PcrAxisUnit? Find(int unitId) => byId.TryGetValue(unitId, out var unit) ? unit : null;
    public string NameOf(int unitId) => byId.TryGetValue(unitId, out var unit)
        ? unit.DisplayName : unitId.ToString(CultureInfo.InvariantCulture);
    public static PcrAxisCatalog Load(string repository) => LoadFrom(Path.GetFullPath(repository));

    public static PcrAxisCatalog LoadFrom(string repositoryRoot)
    {
        if (string.IsNullOrWhiteSpace(repositoryRoot) || !Path.IsPathFullyQualified(repositoryRoot))
            throw new InvalidDataException("角色目录需要 checkout 或安装目录的绝对路径。");
        var pack = Path.Combine(repositoryRoot, "assets", "labyrinth", "character-pack");
        var bytes = ReadFile(Path.Combine(pack, "characters.landosolroster.json"), "原角色目录");
        JObject root;
        try
        {
            using var stream = new MemoryStream(bytes);
            using var text = new StreamReader(stream, StrictUtf8);
            using var reader = new JsonTextReader(text) { DateParseHandling = DateParseHandling.None, MaxDepth = 24 };
            root = JObject.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            if (reader.Read()) throw new InvalidDataException("原角色目录后有多余内容。");
        }
        catch (Exception ex) when (ex is JsonException or DecoderFallbackException)
        { throw new InvalidDataException("原角色目录格式无效或字段重复。", ex); }
        if (root["schemaVersion"]?.Type != JTokenType.Integer || (int)root["schemaVersion"]! != 1
            || root["characters"] is not JArray rows || rows.Count is < 1 or > 2000)
            throw new InvalidDataException("原角色目录版本或角色列表无效。");
        var icons = ReadIconPaths(pack);
        var widths = new Dictionary<int, int>();
        IReadOnlySet<int>? playableUnits = null;
        string? unitFactsError = null;
        try
        {
            var facts = PcrAxisUnitFacts.Load(Path.Combine(repositoryRoot, "data", "labyrinth", "master-cn"));
            widths = new Dictionary<int, int>(facts.SearchAreaWidths);
            playableUnits = facts.PlayableUnitIds;
        }
        catch (Exception ex)
        {
            unitFactsError = ex.Message;
        }
        var attributes = ReadUnitAttributes(repositoryRoot, out var attributeNames);
        var units = new List<PcrAxisUnit>();
        foreach (var row in rows)
        {
            if (row is not JObject entry) throw new InvalidDataException("原角色目录包含未知行。");
            if ((string?)entry["id"] is not { Length: > 0 and <= 8 } rawId
                || rawId.Any(c => c is < '0' or > '9') || rawId[0] == '0')
                throw new InvalidDataException("原角色目录编号无效。");
            var shortId = int.Parse(rawId, NumberStyles.None, CultureInfo.InvariantCulture);
            if (entry["name"] is not JValue nameToken || nameToken.Type != JTokenType.String
                || (string?)nameToken is not { Length: > 0 and <= 100 } name)
                throw new InvalidDataException("原角色目录名称无效。");
            if (entry["available"] is JValue available && available.Type == JTokenType.Boolean && !(bool)available)
                continue;
            // The pack keeps the four digit character id; battle plans use id * 100 + 1.
            var unitId = shortId * 100 + 1;
            if (shortId is <= 0 or > 1_000_000 || unitId is < 1 or > 100_000_000)
                throw new InvalidDataException("原角色目录编号超出范围。");
            if (shortId == 1000 || name == "未知角色") continue;
            var official = entry["officialName"] is JValue officialToken && officialToken.Type == JTokenType.String
                ? (string?)officialToken ?? "" : "";
            var aliases = entry["aliases"] is JArray aliasRows
                ? string.Join(" ", aliasRows.Values<string>().Where(alias => !string.IsNullOrWhiteSpace(alias)))
                : "";
            var display = official.Length > 0 ? official : name;
            var search = string.Join(" ", new[] { name, official, aliases }.Where(value => value.Length > 0));
            units.Add(new PcrAxisUnit(unitId, name, display, search, icons.GetValueOrDefault(rawId),
                widths.GetValueOrDefault(unitId), attributes.GetValueOrDefault(unitId),
                playableUnits is null || playableUnits.Contains(unitId)));
        }
        if (units.Count is < 1 or > 2000 || units.Select(unit => unit.UnitId).Distinct().Count() != units.Count)
            throw new InvalidDataException("原角色目录编号重复或数量异常。");
        units.Sort((left, right) => left.UnitId.CompareTo(right.UnitId));
        return new PcrAxisCatalog(units, Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant(),
            unitFactsError, attributeNames);
    }

    private static byte[] ReadFile(string path, string label)
    {
        if (!File.Exists(path)) throw new InvalidDataException(label + "缺失，请检查安装或 checkout 是否完整。");
        using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (file.Length is <= 0 or > 16 * 1024 * 1024) throw new InvalidDataException(label + "为空或超过 16 MiB。");
        var data = new byte[(int)file.Length];
        file.ReadExactly(data);
        if (file.ReadByte() != -1) throw new IOException(label + "读取时发生变化，请重试。");
        return data;
    }

    // Icons only decorate the picker, so a missing or malformed icons.json must
    // never block saving. Prefer PNG, then the 6/3/1 star variants.
    private static Dictionary<string, string> ReadIconPaths(string pack)
    {
        var result = new Dictionary<string, string>(StringComparer.Ordinal);
        try
        {
            var indexPath = Path.Combine(pack, "icons.json");
            if (!File.Exists(indexPath)) return result;
            var index = JObject.Parse(File.ReadAllText(indexPath, Encoding.UTF8));
            if (index["characterIcons"] is not JArray rows) return result;
            var grouped = rows.OfType<JObject>()
                .Select(row => new
                {
                    Owner = (string?)row["ownerId"],
                    Variant = (string?)row["variant"] ?? "",
                    File = ((string?)row["file"])?.Replace('\\', '/'),
                    Png = (string?)row["format"] == "png"
                })
                .Where(row => !string.IsNullOrEmpty(row.Owner) && !string.IsNullOrEmpty(row.File))
                .GroupBy(row => row.Owner!);
            foreach (var group in grouped)
            {
                var file = group
                    .OrderBy(row => row.Png ? 0 : 1)
                    .ThenBy(row => row.Variant switch { "61" => 0, "31" => 1, "11" => 2, _ => 3 })
                    .Select(row => row.File!)
                    .First();
                result[group.Key] = Path.Combine(pack, file.Replace('/', Path.DirectorySeparatorChar));
            }
        }
        catch
        {
            result.Clear();
        }
        return result;
    }

    // Element attributes (火/水/风/光/暗) come from the packed guide snapshot,
    // not from the master database. A missing snapshot only hides the filter tabs.
    private static Dictionary<int, int> ReadUnitAttributes(string repositoryRoot,
        out Dictionary<int, string> attributeNames)
    {
        var result = new Dictionary<int, int>();
        attributeNames = new Dictionary<int, string>();
        try
        {
            var guide = Path.Combine(repositoryRoot, "assets", "guide");
            if (!Directory.Exists(guide)) return result;
            var file = Directory.GetFiles(guide, "account-progress-*.json")
                .OrderBy(path => path, StringComparer.Ordinal)
                .LastOrDefault();
            if (file == null) return result;
            var bytes = ReadFile(file, "角色属性资料");
            JObject root;
            using (var stream = new MemoryStream(bytes))
            using (var text = new StreamReader(stream, StrictUtf8))
            using (var reader = new JsonTextReader(text) { DateParseHandling = DateParseHandling.None, MaxDepth = 12 })
            {
                root = JObject.Load(reader, new JsonLoadSettings
                    { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
                if (reader.Read()) return result;
            }
            if (root["unit_attributes"] is not JObject rows) return result;
            var names = new Dictionary<int, string>();
            if (root["attribute_names"] is JObject nameRows)
            {
                foreach (var property in nameRows.Properties())
                {
                    if (!int.TryParse(property.Name, NumberStyles.None, CultureInfo.InvariantCulture, out var id)
                        || id is < 1 or > 5 || property.Value.Type != JTokenType.String
                        || (string?)property.Value is not { Length: > 0 and <= 8 } name) continue;
                    names[id] = name;
                }
            }
            foreach (var property in rows.Properties())
            {
                if (!int.TryParse(property.Name, NumberStyles.None, CultureInfo.InvariantCulture, out var unitId)
                    || unitId is < 1 or > 100_000_000 || property.Value.Type != JTokenType.Integer) continue;
                var attribute = (int)property.Value!;
                if (attribute is >= 1 and <= 5) result[unitId] = attribute;
            }
            if (result.Count == 0 || names.Count == 0)
            {
                result.Clear();
                names.Clear();
            }
            attributeNames = names;
        }
        catch
        {
            result.Clear();
            attributeNames.Clear();
        }
        return result;
    }

    public int Resolve(string text)
    {
        text = text.Trim();
        if (text.Length == 0) throw new InvalidDataException("角色尚未选择。");
        var tail = text.Split('·').Last().Trim();
        if (int.TryParse(tail, NumberStyles.None, CultureInfo.InvariantCulture, out var id) && byId.ContainsKey(id)) return id;
        var exact = Units.Where(unit => unit.DisplayName == text || unit.Name == text).ToArray();
        if (exact.Length == 1) return exact[0].UnitId;
        var loose = Units.Where(unit => unit.SearchText.Contains(text, StringComparison.OrdinalIgnoreCase)
            || unit.DisplayName.Contains(text, StringComparison.OrdinalIgnoreCase)).ToArray();
        if (exact.Length > 1 || loose.Length > 1) throw new InvalidDataException("角色名称对应多个形态，请选择带编号的一项。");
        if (loose.Length == 1) return loose[0].UnitId;
        throw new InvalidDataException("角色未对应原角色目录：" + text);
    }
}

public sealed class PcrAxisStep
{
    [JsonProperty("remaining_seconds")] public int RemainingSeconds { get; set; }
    [JsonProperty("unit_id")] public int UnitId { get; set; }
    [JsonProperty("action")] public string Action { get; set; } = PcrAxisRunner.UbAction;
    [JsonProperty("auto")] public bool? Auto { get; set; }
    [JsonProperty("set_by_unit")] public Dictionary<string, bool> SetByUnit { get; set; } = new(StringComparer.Ordinal);
}

public sealed class PcrAxisDocument
{
    public const int CurrentVersion = 1;
    [JsonProperty("version")] public int Version { get; set; } = CurrentVersion;
    [JsonProperty("units")] public List<int> Units { get; set; } = new();
    [JsonProperty("stars")] public List<int> Stars { get; set; } = new();
    [JsonProperty("battle_speed")] public int BattleSpeed { get; set; } = 1;
    [JsonProperty("auto")] public bool Auto { get; set; } = true;
    [JsonProperty("set_by_unit")] public Dictionary<string, bool> SetByUnit { get; set; } = new(StringComparer.Ordinal);
    [JsonProperty("axis")] public List<PcrAxisStep> Axis { get; set; } = new();
    [JsonProperty("confirmed_for")] public string? ConfirmedFor { get; set; }
}

// Saved axis data plus the canonical request. Nothing here creates a device,
// session or Agent; RequireStartAllowed only revalidates the saved document and
// RequireRequest rebuilds the exact request this file would create.
public static class PcrAxisRunner
{
    public const string ProfileId = "pcr-axis-v1";
    public const string ProfileName = "打轴器";
    public const string Kind = "axis_runner";
    public const string Adapter = "axis_runner_v1";
    public const string UbAction = "ub";
    // 0 is not a player unit id, so the saved axis can name a BOSS UB step with
    // unit_id 0 while character steps keep their real unit id.
    public const int BossUnitId = 0;
    public const string BossName = "BOSS";
    public const string ConfigRequired = "[axis_runner_config_required]";
    public const string CatalogUnavailable = "[axis_runner_catalog_unavailable]";
    public const string SpeedUnsupported = "[axis_runner_speed_unsupported]";
    public const string StepSecondsUnsupported = "[axis_runner_step_seconds_unsupported]";
    public const int MaxSteps = 90;
    // The opening pause/resume leaves about 85 seconds before the battle ends, so
    // a confirmed step above this can never be reached. The saved range stays 0..89.
    public const int MaxExecutableSeconds = 85;
    private static readonly HashSet<string> DocumentKeys = new(StringComparer.Ordinal)
        { "version", "units", "stars", "battle_speed", "auto", "set_by_unit", "axis", "confirmed_for" };
    private static readonly HashSet<string> StepKeys = new(StringComparer.Ordinal)
        { "remaining_seconds", "unit_id", "action", "auto", "set_by_unit" };
    private static readonly HashSet<string> RequestKeys = new(StringComparer.Ordinal)
        { "version", "kind", "units", "stars", "battle_speed", "auto", "set_by_unit", "axis", "confirmed_for", "adapter", "execution_available" };
    private static readonly HashSet<string> RequestUnitKeys = new(StringComparer.Ordinal) { "unit_id", "name" };
    private static readonly HashSet<string> RequestStepKeys = new(StringComparer.Ordinal)
        { "remaining_seconds", "unit_id", "name", "action", "auto", "set_by_unit" };
    private static readonly HashSet<int> Speeds = new() { 1, 2, 4 };
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);

    public static string StatePath(string configDirectory) => Path.Combine(configDirectory, "axis-runner.json");
    public static string DefaultStatePath => StatePath(AppPaths.ConfigDirectory);

    public static string Fingerprint(PcrAxisDocument document)
    {
        var copy = JObject.FromObject(document);
        copy.Remove("confirmed_for");
        return PcrClanGuide.Hash(Encoding.UTF8.GetBytes(PcrClanGuide.Canonical(copy).ToString(Formatting.None)));
    }

    public static PcrAxisDocument Read(string path, out string? stamp) => Read(path, out stamp, PcrClanGuide.Stamp);
    internal static PcrAxisDocument Read(string path, out string? stamp, Func<string, string?> readSavedStamp)
    {
        stamp = null;
        if (!File.Exists(path)) return new();
        var bytes = PcrGuideData.ReadLocal(Path.GetFullPath(path));
        JObject root;
        try
        {
            using var stream = new MemoryStream(bytes);
            using var text = new StreamReader(stream, StrictUtf8);
            using var reader = new JsonTextReader(text) { DateParseHandling = DateParseHandling.None, MaxDepth = 32 };
            root = JObject.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            if (reader.Read()) throw new InvalidDataException("打轴器配置后有多余内容。");
        }
        catch (Exception ex) when (ex is JsonException or DecoderFallbackException)
        { throw new InvalidDataException("打轴器配置格式无效或字段重复，请保留原文件。", ex); }
        Shape(root);
        PcrAxisDocument document;
        try { document = root.ToObject<PcrAxisDocument>() ?? throw new InvalidDataException("打轴器配置为空。"); }
        catch (Exception ex) when (ex is JsonException or InvalidCastException or FormatException or OverflowException)
        { throw new InvalidDataException("打轴器配置字段类型无效，请保留原文件。", ex); }
        document.Units ??= new(); document.Stars ??= new(); document.Axis ??= new();
        document.SetByUnit ??= new(StringComparer.Ordinal);
        if (document.Axis.Any(step => step == null)) throw new InvalidDataException("打轴器轴步骤为空。");
        foreach (var step in document.Axis)
        {
            step.SetByUnit ??= new(StringComparer.Ordinal);
            step.Action ??= "";
        }
        stamp = PcrClanGuide.Hash(bytes);
        return document;
    }

    private static void Shape(JObject root)
    {
        if (root.Properties().Any(p => !DocumentKeys.Contains(p.Name)))
            throw new InvalidDataException("打轴器配置包含未知字段，请保留原文件。");
        if (Int(root["version"], "版本", 1, 1) != PcrAxisDocument.CurrentVersion)
            throw new InvalidDataException("不支持此打轴器配置版本。");
        if (root["units"] is not JArray units || units.Count > 5)
            throw new InvalidDataException("打轴器五人数目无效。");
        foreach (var unit in units) _ = Int(unit, "角色编号", 1, 100_000_000);
        if (root["stars"] is not JArray stars || stars.Count > 5)
            throw new InvalidDataException("打轴器星级数目无效。");
        foreach (var star in stars) _ = Int(star, "战斗星级", 1, 6);
        _ = Int(root["battle_speed"], "战斗倍速", 1, 4);
        if (root["auto"]?.Type != JTokenType.Boolean) throw new InvalidDataException("打轴器开场 AUTO 无效。");
        Object(root["set_by_unit"], "开场 SET");
        if (root["axis"] is not JArray axis || axis.Count > MaxSteps)
            throw new InvalidDataException("打轴器轴步骤过多。");
        foreach (var token in axis)
        {
            if (token is not JObject step || step.Properties().Any(p => !StepKeys.Contains(p.Name)))
                throw new InvalidDataException("打轴器轴步骤格式无效。");
            _ = Int(step["remaining_seconds"], "剩余秒数", 0, 89);
            _ = Int(step["unit_id"], "角色编号", 0, 100_000_000);
            if (step["action"]?.Type != JTokenType.String || (string)step["action"]! != UbAction)
                throw new InvalidDataException("打轴器轴动作只支持 UB。");
            if (step["auto"]?.Type is not (JTokenType.Null or JTokenType.Boolean))
                throw new InvalidDataException("打轴器轴 AUTO 只能为开启、关闭或不变。");
            Object(step["set_by_unit"], "轴 SET");
        }
        if (root["confirmed_for"]?.Type is not (JTokenType.Null or JTokenType.String))
            throw new InvalidDataException("打轴器确认摘要无效。");
        if (root["confirmed_for"]?.Type == JTokenType.String)
        {
            var digest = (string)root["confirmed_for"]!;
            if (digest.Length != 64 || digest.Any(c => !(c is >= '0' and <= '9' or >= 'a' and <= 'f')))
                throw new InvalidDataException("打轴器确认摘要无效。");
        }
    }

    private static int Int(JToken? token, string label, int min, int max)
    {
        if (token?.Type != JTokenType.Integer || !long.TryParse(token.ToString(), out var value) || value < min || value > max)
            throw new InvalidDataException("打轴器" + label + "无效。");
        return (int)value;
    }

    private static void Object(JToken? token, string label)
    {
        if (token is not JObject map) throw new InvalidDataException("打轴器" + label + "格式无效。");
        foreach (var property in map.Properties())
        {
            if (!int.TryParse(property.Name, NumberStyles.None, CultureInfo.InvariantCulture, out var id)
                || id is < 1 or > 100_000_000 || property.Value.Type != JTokenType.Boolean)
                throw new InvalidDataException("打轴器" + label + "只能对应本队角色。");
        }
    }

    public static void Validate(PcrAxisDocument document, PcrAxisCatalog catalog)
    {
        if (document.Version != PcrAxisDocument.CurrentVersion)
            throw new InvalidDataException("不支持此打轴器配置版本。");
        var units = document.Units ?? new();
        if (units.Count != 5 || units.Distinct().Count() != 5)
            throw new InvalidDataException("请核对完整五人队伍，角色不得重复。");
        if (units.Any(id => catalog.Find(id) == null))
            throw new InvalidDataException("五人队伍包含原角色目录之外的角色。");
        var stars = document.Stars ?? new();
        if (stars.Count != 5 || stars.Any(star => star is < 1 or > 6))
            throw new InvalidDataException("请核对五人的战斗星级（1～6）。");
        if (!Speeds.Contains(document.BattleSpeed))
            throw new InvalidDataException("战斗倍速只能为 1、2 或 4 倍。");
        var sets = document.SetByUnit ?? new();
        var keys = units.Select(id => id.ToString(CultureInfo.InvariantCulture)).ToArray();
        if (sets.Count != 5 || !sets.Keys.ToHashSet(StringComparer.Ordinal).SetEquals(keys))
            throw new InvalidDataException("开场 SET 必须对应本队五人的角色编号。");
        var axis = document.Axis ?? new();
        if (axis.Count > MaxSteps) throw new InvalidDataException("轴步骤不能超过 " + MaxSteps + " 条。");
        var previous = 90;
        foreach (var step in axis)
        {
            if (step == null) throw new InvalidDataException("轴步骤为空。");
            // Real axes can run several ordered actions on the same remaining second
            // (UB -> SET change -> next UB). Rows must not go backwards in time, but
            // equal seconds are allowed and execute in row order.
            if (step.RemainingSeconds is < 0 or > 89 || step.RemainingSeconds > previous)
                throw new InvalidDataException("轴须按剩余秒数从大到小排列；同一秒可有多行，按行的先后顺序执行。");
            previous = step.RemainingSeconds;
            if (step.UnitId != BossUnitId && !units.Contains(step.UnitId))
                throw new InvalidDataException("轴步骤的角色不在本队五人中。");
            if (step.Action != UbAction) throw new InvalidDataException("轴动作只支持 UB。");
            var stepSets = step.SetByUnit ?? new();
            if (!stepSets.Keys.ToHashSet(StringComparer.Ordinal).IsSubsetOf(keys))
                throw new InvalidDataException("轴步骤的 SET 只对应本队角色。");
        }
    }

    public static string Save(PcrAxisDocument document, string path, string? expectedHash, bool confirm, PcrAxisCatalog catalog)
        => Save(document, path, expectedHash, confirm, catalog, PcrClanGuide.Stamp);
    internal static string Save(PcrAxisDocument document, string path, string? expectedHash, bool confirm,
        PcrAxisCatalog catalog, Func<string, string?> readSavedStamp)
    {
        if (confirm) Validate(document, catalog);
        document.ConfirmedFor = confirm ? Fingerprint(document) : null;
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        using var gate = new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        if (PcrClanGuide.Stamp(path) != expectedHash)
            throw new IOException("打轴器配置已被其他窗口修改，请重新打开；原文件未覆盖。");
        var json = JsonConvert.SerializeObject(document, Formatting.Indented);
        JsonHelper.SaveJsonTextAtomicallyOrThrow(path, json);
        var expected = PcrClanGuide.Hash(Encoding.UTF8.GetBytes(json));
        if (readSavedStamp(path) != expected) throw new IOException("打轴器配置写后核对失败，请重新打开。");
        return expected;
    }

    public static JObject CreateRequest(PcrAxisDocument document, PcrAxisCatalog catalog)
    {
        Validate(document, catalog);
        if (document.ConfirmedFor == null || document.ConfirmedFor != Fingerprint(document))
            throw new InvalidOperationException("打轴器配置尚未核对保存。" + ConfigRequired);
        var units = new JArray(document.Units.Select(id => new JObject
            { ["unit_id"] = id, ["name"] = catalog.NameOf(id) }));
        var axis = new JArray(document.Axis.Select(step => new JObject
        {
            ["remaining_seconds"] = step.RemainingSeconds,
            ["unit_id"] = step.UnitId,
            ["name"] = step.UnitId == BossUnitId ? BossName : catalog.NameOf(step.UnitId),
            ["action"] = UbAction,
            ["auto"] = step.Auto.HasValue ? new JValue(step.Auto.Value) : JValue.CreateNull(),
            ["set_by_unit"] = JObject.FromObject(step.SetByUnit ?? new Dictionary<string, bool>())
        }));
        return new JObject
        {
            ["version"] = 1, ["kind"] = Kind, ["units"] = units, ["stars"] = new JArray(document.Stars),
            ["battle_speed"] = document.BattleSpeed, ["auto"] = document.Auto,
            ["set_by_unit"] = JObject.FromObject(document.SetByUnit ?? new Dictionary<string, bool>()),
            ["axis"] = axis, ["confirmed_for"] = document.ConfirmedFor,
            ["adapter"] = Adapter, ["execution_available"] = true
        };
    }

    // Builds the request for an explicit Start from the confirmed saved document.
    // Every failure stays fail-closed with the existing configuration/catalog codes.
    public static JObject CreateStartRequest(string configDirectory)
    {
        var (document, catalog) = ConfirmedDocument(StatePath(configDirectory), ResolveRepository());
        return CreateRequest(document, catalog);
    }

    // Validates a request that came back through the pipeline parameter. Only the
    // request this file would rebuild from the same data is accepted; anything else
    // is rejected as invalid data before it can reach the Agent binding.
    public static JObject RequireRequest(JObject value)
    {
        if (value is null) throw new InvalidDataException("打轴器执行请求为空。");
        if (!value.Properties().Select(property => property.Name).ToHashSet(StringComparer.Ordinal).SetEquals(RequestKeys))
            throw new InvalidDataException("打轴器执行请求字段无效。");
        _ = Int(value["version"], "执行请求版本", 1, 1);
        if (value["kind"]?.Type != JTokenType.String || (string)value["kind"]! != Kind)
            throw new InvalidDataException("打轴器执行请求类型无效。");
        if (value["adapter"]?.Type != JTokenType.String || (string)value["adapter"]! != Adapter)
            throw new InvalidDataException("打轴器执行请求适配器无效。");
        if (value["execution_available"]?.Type != JTokenType.Boolean || !(bool)value["execution_available"]!)
            throw new InvalidDataException("打轴器执行请求尚未开放执行。");
        if (value["units"] is not JArray units || units.Count != 5)
            throw new InvalidDataException("打轴器执行请求五人数目无效。");
        var document = new PcrAxisDocument();
        foreach (var row in units)
        {
            if (row is not JObject unit
                || !unit.Properties().Select(property => property.Name).ToHashSet(StringComparer.Ordinal).SetEquals(RequestUnitKeys))
                throw new InvalidDataException("打轴器执行请求角色行无效。");
            document.Units.Add(Int(unit["unit_id"], "执行请求角色编号", 1, 100_000_000));
            _ = Text(unit["name"], "执行请求角色名称");
        }
        if (value["stars"] is not JArray stars || stars.Count != 5)
            throw new InvalidDataException("打轴器执行请求星级无效。");
        foreach (var star in stars) document.Stars.Add(Int(star, "执行请求战斗星级", 1, 6));
        document.BattleSpeed = Int(value["battle_speed"], "执行请求战斗倍速", 1, 4);
        if (value["auto"]?.Type != JTokenType.Boolean)
            throw new InvalidDataException("打轴器执行请求开场 AUTO 无效。");
        document.Auto = (bool)value["auto"]!;
        document.SetByUnit = BoolMap(value["set_by_unit"], "开场 SET");
        if (value["axis"] is not JArray axis || axis.Count > MaxSteps)
            throw new InvalidDataException("打轴器执行请求轴步骤无效。");
        foreach (var token in axis)
        {
            if (token is not JObject step
                || !step.Properties().Select(property => property.Name).ToHashSet(StringComparer.Ordinal).SetEquals(RequestStepKeys))
                throw new InvalidDataException("打轴器执行请求轴步骤格式无效。");
            if (step["action"]?.Type != JTokenType.String || (string)step["action"]! != UbAction)
                throw new InvalidDataException("打轴器执行请求轴动作只支持 UB。");
            if (step["auto"]?.Type is not (JTokenType.Null or JTokenType.Boolean))
                throw new InvalidDataException("打轴器执行请求轴 AUTO 只能为开启、关闭或不变。");
            document.Axis.Add(new PcrAxisStep
            {
                RemainingSeconds = Int(step["remaining_seconds"], "执行请求剩余秒数", 0, 89),
                UnitId = Int(step["unit_id"], "执行请求角色编号", 0, 100_000_000),
                Action = UbAction,
                Auto = step["auto"]!.Type == JTokenType.Null ? null : (bool)step["auto"]!,
                SetByUnit = BoolMap(step["set_by_unit"], "轴 SET")
            });
            _ = Text(step["name"], "执行请求轴名称");
        }
        var confirmed = Text(value["confirmed_for"], "执行请求确认摘要");
        if (confirmed.Length != 64 || confirmed.Any(c => !(c is >= '0' and <= '9' or >= 'a' and <= 'f')))
            throw new InvalidDataException("打轴器执行请求确认摘要无效。");
        document.ConfirmedFor = confirmed;
        var catalog = LoadCatalog();
        Validate(document, catalog);
        if (document.ConfirmedFor != Fingerprint(document))
            throw new InvalidDataException("打轴器执行请求确认摘要与内容不符。");
        var rebuilt = CreateRequest(document, catalog);
        if (!JToken.DeepEquals(rebuilt, value))
            throw new InvalidDataException("打轴器执行请求与已保存的轴不一致。");
        return rebuilt;
    }

    private static string ResolveRepository() => string.IsNullOrWhiteSpace(PcrAlphaOwner.Repository)
        ? PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory) : PcrAlphaOwner.Repository;

    private static PcrAxisCatalog LoadCatalog()
    {
        try { return PcrAxisCatalog.Load(ResolveRepository()); }
        catch (Exception ex)
        { throw new InvalidOperationException("打轴器角色目录不可用，本次不操作游戏。" + CatalogUnavailable, ex); }
    }

    private static (PcrAxisDocument Document, PcrAxisCatalog Catalog) ConfirmedDocument(string statePath,
        string repository)
    {
        PcrAxisCatalog catalog;
        try { catalog = PcrAxisCatalog.Load(repository); }
        catch (Exception ex)
        { throw new InvalidOperationException("打轴器角色目录不可用，本次不操作游戏。" + CatalogUnavailable, ex); }
        var document = Read(statePath, out _);
        try { Validate(document, catalog); }
        catch (Exception ex) { throw new InvalidOperationException("请先在打轴器页核对五人和轴并保存。" + ConfigRequired, ex); }
        if (document.ConfirmedFor == null || document.ConfirmedFor != Fingerprint(document))
            throw new InvalidOperationException("打轴器配置已修改或尚未核对保存。" + ConfigRequired);
        return (document, catalog);
    }

    private static string Text(JToken? token, string label)
    {
        var text = token?.Type == JTokenType.String ? (string?)token : null;
        if (text is not { Length: > 0 and <= 100 })
            throw new InvalidDataException("打轴器" + label + "无效。");
        return text;
    }

    private static Dictionary<string, bool> BoolMap(JToken? token, string label)
    {
        if (token is not JObject map) throw new InvalidDataException("打轴器" + label + "格式无效。");
        var result = new Dictionary<string, bool>(StringComparer.Ordinal);
        foreach (var property in map.Properties())
        {
            if (property.Value.Type != JTokenType.Boolean)
                throw new InvalidDataException("打轴器" + label + "只能对应本队角色。");
            result[property.Name] = (bool)property.Value;
        }
        return result;
    }

    public static void RequireStartAllowed(string configDirectory)
        => RequireStartAllowed(StatePath(configDirectory), ResolveRepository());

    public static void RequireStartAllowed(string statePath, string repository)
    {
        var (document, _) = ConfirmedDocument(statePath, repository);
        // Saving and validation still accept 4x, but in-battle execution polls the HUD
        // per game second and 4x is only ~250 ms per game second: refuse before any
        // device input instead of starting an axis that cannot be read every second.
        if (document.BattleSpeed == 4)
            throw new InvalidOperationException(
                "战斗内打轴只支持 1 倍速或 2 倍速，4 倍速下无法保证逐秒读数，请在打轴器页把战斗倍速改为 1 或 2 并重新核对保存。"
                + SpeedUnsupported);
        if (document.Axis?.Any(step => step is { RemainingSeconds: > MaxExecutableSeconds }) == true)
            throw new InvalidOperationException(
                "轴步骤的剩余秒数最多只能到 85；开局暂停后无法保证执行这些步，请把超过的步改到 85 或以内并重新核对保存。"
                + StepSecondsUnsupported);
    }

    public static string Describe(PcrAxisDocument document, PcrAxisCatalog catalog)
    {
        if (document.Units is not { Count: 5 }) return "尚未选定五人。";
        return string.Join(" / ", document.Units.Select((id, index) =>
            (index + 1).ToString(CultureInfo.InvariantCulture) + "." + catalog.NameOf(id)))
            + " · " + document.BattleSpeed + " 倍速 · 轴 " + (document.Axis?.Count ?? 0) + " 步";
    }
}
