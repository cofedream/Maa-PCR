using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using MFAAvalonia.Helper;
using CommunityToolkit.Mvvm.ComponentModel;
using Newtonsoft.Json;

namespace MFAAvalonia.Pcr;

public sealed class PcrGuideCondition
{
    public int? UnitId { get; set; }
    public string Character { get; set; } = "";
    public string Form { get; set; } = "";
    public string Field { get; set; } = "持有";
    public string Comparison { get; set; } = "=";
    public string Expected { get; set; } = "是";
    public string Evidence { get; set; } = "";
}

public sealed class PcrGuideFact : ObservableObject
{
    public int? UnitId { get; set; }
    public string Character { get; set; } = "";
    public string Form { get; set; } = "";
    public string Field { get; set; } = "持有";
    public string Value { get; set; } = "";
    public string Source { get; set; } = "";
    private bool confirmed;
    public bool Confirmed { get => confirmed; set => SetProperty(ref confirmed, value); }
}

public sealed class PcrGuideInput
{
    [JsonProperty(NullValueHandling = NullValueHandling.Ignore)]
    public Dictionary<int, bool?>? OpeningSets { get; set; }
    [JsonProperty(DefaultValueHandling = DefaultValueHandling.Ignore)]
    public bool OpeningConfirmed { get; set; }
    public PcrGuideIdentity? Identity { get; set; }
    [JsonProperty(DefaultValueHandling = DefaultValueHandling.Ignore)]
    public bool RequiresImageReview { get; set; }
    public PcrGuideCatalog? Catalog { get; set; }
    public PcrGuideSnapshot? Snapshot { get; set; }
    public bool SnapshotConfirmed { get; set; }
    public string Title { get; set; } = "";
    public string SourceUrl { get; set; } = "";
    public string Material { get; set; } = "";
    public string RetrievedOn { get; set; } = "";
    public string ValidThrough { get; set; } = "";
    public bool SourceConfirmed { get; set; }
    public string GuideServer { get; set; } = "";
    public string GuideStage { get; set; } = "";
    public string GuideVersion { get; set; } = "";
    public string Mode { get; set; } = "";
    public bool CoverageConfirmed { get; set; }
    public string TargetServer { get; set; } = "";
    public string TargetStage { get; set; } = "";
    public string TargetVersion { get; set; } = "";
    public string AccountLabel { get; set; } = "";
    public string AccountServer { get; set; } = "";
    public string AccountVersion { get; set; } = "";
    public string AccountObservedOn { get; set; } = "";
    public List<PcrGuideCondition> Conditions { get; set; } = new();
    public List<PcrGuideFact> Facts { get; set; } = new();
}

public sealed record PcrGuideFinding(string Status, string Item, string Detail, string Source);
public sealed record PcrGuideReport(string InputHash, DateTimeOffset CheckedAt, string Summary,
    IReadOnlyList<PcrGuideFinding> Findings)
{
    // 显示用渲染，不写入磁盘：报告数据（Summary/Findings）始终是简体原文。
    [JsonIgnore]
    public string Text => Summary + "\n" + PcrText.T("pcr.guide.review.text") + CheckedAt.ToLocalTime().ToString("yyyy-MM-dd HH:mm") +
        "\n" + PcrText.T("pcr.guide.review.text_2") + "\n\n" + string.Join("\n\n", Findings.Select(f =>
            $"【{f.Status}】{f.Item}\n{f.Detail}\n" + PcrText.T("pcr.guide.review.text_3") + f.Source));
}

public sealed class PcrGuideDocument
{
    public int SchemaVersion { get; set; } = 1;
    public PcrGuideInput Input { get; set; } = new();
    public PcrGuideReport? Report { get; set; }
}

// Read-only facts never create a plan, grant, controller or game action.
public static class PcrGuideReview
{
    private static readonly JsonSerializerSettings JsonSettings = new()
    {
        MissingMemberHandling = MissingMemberHandling.Error,
        MaxDepth = 16,
        TypeNameHandling = TypeNameHandling.None
    };
    public static string Serialize(object value) => JsonConvert.SerializeObject(value, Formatting.Indented);
    public static string Fingerprint(PcrGuideInput input) => Convert.ToHexString(
        SHA256.HashData(Encoding.UTF8.GetBytes(Serialize(input))));
    public static PcrGuideDocument Parse(string json)
    {
        if (json.Length > 1_000_000) throw new InvalidDataException("资料过大，请只保留本队相关内容。");
        var doc = JsonConvert.DeserializeObject<PcrGuideDocument>(json, JsonSettings)
            ?? throw new InvalidDataException("资料为空。");
        if (doc.SchemaVersion != 1 || doc.Input == null) throw new InvalidDataException("不支持的攻略资料格式。");
        Validate(doc.Input);
        return doc;
    }
    public static void Validate(PcrGuideInput input)
    {
        if (input.Conditions == null || input.Facts == null || input.Conditions.Count > 100 || input.Facts.Count > 300
            || input.Conditions.Any(x => x == null) || input.Facts.Any(x => x == null))
            throw new InvalidDataException("条件或资料列表无效，首版仅用于一队。");
        if (Serialize(input).Length > 200_000) throw new InvalidDataException("资料过大，请只保留本队相关内容。");
        if (input.Catalog != null) PcrGuideData.ValidateCatalog(input.Catalog);
        if (input.Snapshot != null) PcrGuideData.ValidateSnapshot(input.Snapshot);
        if (input.OpeningSets != null && (input.OpeningSets.Count != 5 || input.OpeningSets.Keys.Any(id => id <= 0)))
            throw new InvalidDataException("开场 SET 必须对应五个不同角色编号。");
        if (input.Conditions.Any(c => c.UnitId is <= 0) || input.Facts.Any(f => f.UnitId is <= 0))
            throw new InvalidDataException("角色编号无效。");
    }
    private static string Clean(string? value) => (value ?? "").Trim();
    private static bool Same(string? a, string? b) => Clean(a) == Clean(b);
    private static bool Date(string? value, out DateOnly day) => DateOnly.TryParseExact(value, "yyyy-MM-dd",
        CultureInfo.InvariantCulture, DateTimeStyles.None, out day);
    private static bool Number(string value, out int number) => int.TryParse(value, NumberStyles.None,
        CultureInfo.InvariantCulture, out number) && number >= 0 && number <= 100_000;
    public static bool IsWebSource(string? value) => Uri.TryCreate(value, UriKind.Absolute, out var uri)
        && (uri.Scheme == "https" || uri.Scheme == "http") && string.IsNullOrEmpty(uri.UserInfo);

    public static PcrGuideReport Check(PcrGuideInput input, DateTimeOffset now) => Build(input, now, false);

    /// <summary>仅用于界面显示：与 <see cref="Check"/> 同源，但把文案译为当前语言；结果不写入磁盘。</summary>
    public static PcrGuideReport CheckDisplay(PcrGuideInput input, DateTimeOffset now) => Build(input, now, true);

    private static PcrGuideReport Build(PcrGuideInput input, DateTimeOffset now, bool translate)
    {
        string Tr(string key, params object?[] args) => translate
            ? PcrText.T(key, args)
            : args.Length == 0 ? PcrText.BaseText(key) : string.Format(CultureInfo.CurrentCulture, PcrText.BaseText(key), args);
        Validate(input);
        var result = new List<PcrGuideFinding>();
        var today = DateOnly.FromDateTime(now.LocalDateTime);
        var source = IsWebSource(input.SourceUrl) ? input.SourceUrl : Tr("pcr.guide.review.build");
        void Add(string status, string item, string detail, string? evidence = null) =>
            result.Add(new(status, item, detail, evidence ?? source));
        void Compare(string item, string? expected, string? actual, string evidence)
        {
            if (string.IsNullOrWhiteSpace(expected) || string.IsNullOrWhiteSpace(actual))
                Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.compare"), evidence);
            else Add(Same(expected, actual) ? Tr("pcr.guide.review.compare_2") : Tr("pcr.guide.minimum.build_19"), item,
                Tr("pcr.guide.review.compare_3", expected, actual), evidence);
        }
        var sourceReady = input.SourceConfirmed && IsWebSource(input.SourceUrl) && !string.IsNullOrWhiteSpace(input.Material);
        if (!sourceReady) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_5"), Tr("pcr.guide.review.build_2"));
        var retrievedValid = Date(input.RetrievedOn, out var retrieved) && retrieved <= today;
        var validityReady = Date(input.ValidThrough, out var until) && retrievedValid && until >= retrieved && until >= today;
        if (!validityReady) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_4"), Tr("pcr.guide.review.build_3"));
        Compare(Tr("pcr.guide.minimum.build_3"), input.GuideServer, input.TargetServer, source + Tr("pcr.guide.review.build_4"));
        Compare(Tr("pcr.guide.minimum.build_2"), input.GuideStage, input.TargetStage, source + Tr("pcr.guide.review.build_5"));
        Compare(Tr("pcr.guide.minimum.build_6"), input.GuideVersion, input.TargetVersion, source + Tr("pcr.guide.review.build_6"));
        if (input.Mode != "AUTO" && input.Mode != "SET/AUTO") Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.review.build_7"), Tr("pcr.guide.review.build_8"));
        var account = string.IsNullOrWhiteSpace(input.AccountLabel) ? Tr("pcr.guide.review.build_9") : input.AccountLabel;
        Compare(Tr("pcr.guide.minimum.build_8"), input.TargetServer, input.AccountServer, account + Tr("pcr.guide.review.build_10"));
        Compare(Tr("pcr.guide.minimum.build_10"), input.TargetVersion, input.AccountVersion, account + Tr("pcr.guide.review.build_10"));
        var accountReady = !string.IsNullOrWhiteSpace(input.AccountLabel)
            && Date(input.AccountObservedOn, out var observed) && observed <= today;
        if (!accountReady) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_9"), Tr("pcr.guide.review.build_11"), account);
        if (input.Snapshot is { } snapshot)
        {
            var evidence = Tr("pcr.guide.review.build_12", snapshot.FileName, snapshot.Sha256, snapshot.AccountId, snapshot.ObservedAt);
            if (!input.SnapshotConfirmed) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_7"), Tr("pcr.guide.review.build_13"), evidence);
            var at = PcrGuideData.Observation(snapshot.ObservedAt);
            if (at > now || now - at > TimeSpan.FromHours(24)) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_13"), Tr("pcr.guide.review.build_14"), evidence);
            Compare(Tr("pcr.guide.minimum.build_14"), at.ToLocalTime().ToString("yyyy-MM-dd"), input.AccountObservedOn, evidence);
            Compare(Tr("pcr.guide.minimum.build_11"), snapshot.ContentVersion, input.AccountVersion, evidence);
            Compare(Tr("pcr.guide.minimum.build_12"), "国服 B 站", input.AccountServer, evidence);
            if (input.Catalog == null) Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_16"), Tr("pcr.guide.review.build_15"), evidence);
            else
            {
                Compare(Tr("pcr.guide.minimum.build_17"), snapshot.ContentVersion, input.Catalog.ContentVersion, input.Catalog.Source);
                Compare(Tr("pcr.guide.minimum.build_18"), snapshot.Server, input.Catalog.Server, input.Catalog.Source);
            }
        }
        if (!input.CoverageConfirmed || input.Conditions.Count == 0
            || !input.Conditions.Any(c => c.Field == "持有" && c.Character != "账号"))
            Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.review.build_16"), Tr("pcr.guide.review.build_17"));
        if (PcrGuideIdentity.Required(input))
        {
            if (input.Identity?.Valid() != true)
                Add(Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.minimum.build_15"), Tr("pcr.guide.review.build_18"));
            else Add(input.Identity.Matches(input) ? Tr("pcr.guide.review.compare_2") : Tr("pcr.guide.minimum.build_19"), Tr("pcr.guide.minimum.build_15"),
                Tr("pcr.guide.review.build_19", string.Join("、", input.Identity.Members.Select(m => Tr("pcr.guide.minimum.unknown", m.Name, m.UnitId))),
                    input.Identity.Matches(input) ? Tr("pcr.guide.review.build_20") : Tr("pcr.guide.review.build_21")),
                Tr("pcr.guide.review.build_22", input.Identity.SourceUrl, input.Identity.ImageSha256));
        }
        var trialReady = !result.Any(f => (f.Status == Tr("pcr.guide.minimum.build_19") || f.Status == Tr("pcr.character.data.owner.run_async_9"))
            && f.Item != Tr("pcr.guide.minimum.build_5") && f.Item != Tr("pcr.guide.minimum.build_4") && f.Item != Tr("pcr.guide.minimum.build_6")
            && f.Item != Tr("pcr.guide.review.build_7") && f.Item != Tr("pcr.guide.review.build_16"));
        if (input.OpeningSets != null)
        {
            var complete = input.OpeningConfirmed && input.OpeningSets.Values.All(v => v.HasValue);
            trialReady &= complete;
            Add(complete ? Tr("pcr.guide.review.compare_2") : Tr("pcr.character.data.owner.run_async_9"), Tr("pcr.guide.review.build_23"), complete
                ? Tr("pcr.guide.review.build_24", string.Join("；", input.OpeningSets.Select(p => Tr("pcr.guide.review.build_25", p.Key, p.Value == true ? Tr("pcr.interface.option.alpha_rewards_final.yes.label") : Tr("pcr.interface.option.alpha_rewards_final.no.label")))))
                : Tr("pcr.guide.review.build_26"));
        }
        var owned = new HashSet<(int? Id, string Name, string Form)>();
        foreach (var c in input.Conditions)
        {
            var required = c.Field is "持有" or "SET" or "SET标记";
            var reference = c.Comparison == "参考" && c.Field != "持有";
            var identityReady = !string.IsNullOrWhiteSpace(c.Character) &&
                (c.Character == "账号" || c.UnitId.HasValue || !string.IsNullOrWhiteSpace(c.Form));
            var item = Tr("pcr.guide.review.build_27", c.Character, c.Form, c.Field);
            var evidence = string.IsNullOrWhiteSpace(c.Evidence) ? source + Tr("pcr.guide.review.build_28") : source + " · " + c.Evidence;
            if (!identityReady)
            { trialReady = false; Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_29"), evidence); continue; }
            if (string.IsNullOrWhiteSpace(c.Evidence) || !(input.Material ?? "").Contains(c.Evidence, StringComparison.Ordinal))
                Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_30"), evidence);
            if (c.UnitId.HasValue && input.Catalog?.Units.Any(u => u.UnitId == c.UnitId && u.Name == c.Character) != true)
            { trialReady = false; Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_31"), evidence); continue; }
            if (c.UnitId.HasValue) evidence += Tr("pcr.guide.review.build_32", input.Catalog!.Source, input.Catalog.Sha256, c.UnitId);
            if (c.Field is "SET" or "SET标记" && input.OpeningSets != null)
            { Add(input.OpeningConfirmed ? Tr("pcr.guide.review.compare_2") : Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_33", c.Expected), evidence); continue; }
            var matches = input.Facts.Where(f => Same(f.Field, c.Field) && (c.UnitId.HasValue
                ? f.UnitId == c.UnitId && Same(f.Character, c.Character)
                : !f.UnitId.HasValue && Same(f.Character, c.Character) && Same(f.Form, c.Form))).ToList();
            if (matches.Count != 1)
            {
                trialReady &= !required;
                var otherForm = input.Facts.Any(f => Same(f.Character, c.Character) && !Same(f.Form, c.Form));
                Add(Tr("pcr.character.data.owner.run_async_9"), item, matches.Count > 1 ? Tr("pcr.guide.review.build_34") :
                    otherForm ? Tr("pcr.guide.review.build_35") : Tr("pcr.guide.review.build_36"), evidence);
                continue;
            }
            var fact = matches[0];
            evidence += Tr("pcr.guide.review.build_37", fact.Source, input.AccountObservedOn, account);
            if (!fact.Confirmed || string.IsNullOrWhiteSpace(fact.Source) || string.IsNullOrWhiteSpace(fact.Value) || !accountReady)
            { trialReady &= !required; Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_38"), evidence); continue; }
            bool? matched = null;
            var expected = Clean(c.Expected); var value = Clean(fact.Value);
            var numeric = c.Field is "等级" or "Rank" or "星级" or "解放星级" or "专武1等级" or "专武2等级"
                or "UB等级" or "技能1等级" or "技能2等级" or "EX技能等级";
            if (numeric && (!Number(value, out _) || expected.Length > 0 && !Number(expected, out _)))
            { Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_39"), evidence); continue; }
            if (expected.Length == 0)
            { trialReady &= !required; Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_40", fact.Value), evidence); continue; }
            // Published clear examples are observations, not proven minimum requirements.
            if (reference)
            {
                var equal = numeric ? int.Parse(value, CultureInfo.InvariantCulture) == int.Parse(expected, CultureInfo.InvariantCulture) : value == expected;
                Add(equal ? Tr("pcr.guide.review.build_42") : Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_41", expected, value,
                    equal ? Tr("pcr.guide.review.build_43") : Tr("pcr.guide.review.build_44")), evidence);
                continue;
            }
            if (c.Field == "持有")
            {
                if (c.Comparison == "=" && expected == "是" && (value == "是" || value == "否")) matched = value == "是";
            }
            else if (c.Comparison == "=") matched = value == expected;
            else if (Number(expected, out var need) && Number(value, out var actual))
                matched = c.Comparison switch { ">=" => actual >= need, "<=" => actual <= need, _ => null };
            if (!matched.HasValue) Add(Tr("pcr.character.data.owner.run_async_9"), item, Tr("pcr.guide.review.build_45"), evidence);
            else Add(matched.Value ? Tr("pcr.guide.review.compare_2") : Tr("pcr.guide.minimum.build_19"), item, Tr("pcr.guide.review.build_46", c.Comparison, expected, value), evidence);
            trialReady &= !required || matched == true;
            if (c.Field == "持有" && matched == true && c.Character != "账号") owned.Add((c.UnitId, c.Character, c.Form));
        }
        var team = input.Conditions.Where(c => c.Character != "账号").Select(c => (c.UnitId, c.Character, c.Form)).ToHashSet();
        // Trial advice is not execution permission; the battle path still verifies its own preconditions.
        trialReady &= owned.Count == 5 && owned.SetEquals(team);
        var summary = trialReady ? (input.RequiresImageReview || input.Identity?.ImportedSource != null) && input.Identity?.Executable() != true
                ? Tr("pcr.guide.review.build_47")
                : Tr("pcr.guide.review.build_48")
            : result.Any(f => f.Status == Tr("pcr.guide.minimum.build_19")) ? Tr("pcr.guide.review.build_49")
            : result.Any(f => f.Status == Tr("pcr.character.data.owner.run_async_9")) ? Tr("pcr.guide.review.build_50")
            : result.Any(f => f.Status == Tr("pcr.guide.review.build_42")) ? Tr("pcr.guide.review.build_51")
            : Tr("pcr.guide.review.build_52");
        return new(Fingerprint(input), now, summary, result);
    }

    public static PcrGuideInput RealExample() => new()
    {
        Title = "红焰深域 2-1 · 真实来源待补充",
        SourceUrl = "https://www.bilibili.com/video/BV1Xunyz2E21/",
        RetrievedOn = "2026-10-18",
        Material = "作者：檬猫Neko。来源页面标题将火 2-1 至 2-10 归为 SetAuto 合集；分集列表列出 2-1，另将 2-10 标为半自动。\n本样例仅取得页面文字索引，未取得视频画面中的队伍、练度、强化和操作细节；区服与版本尚未核实。",
        GuideStage = "红焰深域 2-1", Mode = "SET/AUTO", TargetStage = "红焰深域 2-1",
        SourceConfirmed = false, CoverageConfirmed = false
    };

    public static PcrGuideInput TextExample()
    {
        var input = new PcrGuideInput
        {
            Title = "日服红焰深域 2-1 · 文字参考（非国服验证）",
            SourceUrl = "https://gamewith.jp/pricone-re/article/show/449888",
            RetrievedOn = "2026-10-18", GuideServer = "日服", TargetServer = "国服 B 站",
            GuideStage = "红焰深域 2-1", TargetStage = "红焰深域 2-1", Mode = "SET/AUTO",
            SourceConfirmed = true, CoverageConfirmed = false,
            Material = "来源：GameWith 日服火深域攻略的 2-1~2-9 魔法全自动示例，五人均 SET。以下转述作者展示配置，不当作最低练度。\n" +
                "エリス：5 星、Rank 32。\nアメス：5 星、Rank 32，标注突破。\nカスミ：6 星、Rank 32、专武 310，标注突破。\n" +
                "ネネカ：5 星、Rank 32、专武 310。\nアネモネ：5 星、Rank 32。\n" +
                "本次只整理上述队伍字段。页面另列各属性强化数值，尚未逐项整理；角色等级、技能、EX 装备和适用游戏版本仍待核实。" +
                "未将专武栏的横线解释为 0。保留原文角色名，尚未关联国服编号；页面更新日期不作为游戏版本。" +
                "这不是此前檬猫的国服作业，不能合并其区服或配置。"
        };
        foreach (var (name, stars, detail) in new[] {
            ("エリス", "5", "エリス：5 星、Rank 32。"),
            ("アメス", "5", "アメス：5 星、Rank 32，标注突破。"),
            ("カスミ", "6", "カスミ：6 星、Rank 32、专武 310，标注突破。"),
            ("ネネカ", "5", "ネネカ：5 星、Rank 32、专武 310。"),
            ("アネモネ", "5", "アネモネ：5 星、Rank 32。") })
        {
            void Add(string field, string value, string comparison = "参考", string? evidence = null) =>
                input.Conditions.Add(new() { Character = name, Form = "原版（日服名称）", Field = field,
                    Expected = value, Comparison = comparison, Evidence = evidence ?? detail });
            Add("持有", "是", "="); Add("星级", stars); Add("Rank", "32");
            Add("SET", "开启", "=", "五人均 SET");
            if (name is "カスミ" or "ネネカ") Add("专武1等级", "310");
            if (name is "アメス" or "カスミ") Add("限界突破", "是");
        }
        return input;
    }
}

public sealed class PcrGuideStore(string path)
{
    private string? loadedHash;
    private bool loaded;
    private static string Hash(string text) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
    private string? Read()
    {
        try
        {
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            if (stream.Length > 1_000_000) throw new InvalidDataException("资料文件过大。");
            using var reader = new StreamReader(stream, new UTF8Encoding(false, true));
            return reader.ReadToEnd();
        }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }
    public PcrGuideDocument Load()
    {
        loaded = false;
        var text = Read();
        var doc = text == null ? new PcrGuideDocument() : PcrGuideReview.Parse(text);
        loadedHash = text == null ? null : Hash(text);
        loaded = true;
        // Persisted conclusions are never trusted independently of the exact input and today's expiry.
        if (doc.Report != null)
            doc.Report = doc.Report.InputHash == PcrGuideReview.Fingerprint(doc.Input)
                ? PcrGuideReview.Check(doc.Input, DateTimeOffset.Now) : null;
        return doc;
    }
    public void Save(PcrGuideDocument doc)
    {
        if (!loaded) throw new InvalidOperationException("尚未成功读取原文件，禁止覆盖。请保留原文件并排查读取失败。");
        PcrGuideReview.Validate(doc.Input);
        if (doc.Report != null && doc.Report.InputHash != PcrGuideReview.Fingerprint(doc.Input)) doc.Report = null;
        var json = PcrGuideReview.Serialize(doc);
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        using var gate = new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        var current = Read();
        if ((current == null ? null : Hash(current)) != loadedHash)
            throw new IOException("资料文件已被其他窗口修改。请重新打开后再编辑，当前内容未覆盖。");
        JsonHelper.SaveJsonTextAtomicallyOrThrow(path, json);
        loadedHash = Hash(json);
    }
}
