using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed record PcrLoginMode(string Id, string Label, string Tip)
{
    public override string ToString() => Label;

    // Display-only translations. Label/Tip stay the stable channels.json source
    // values used for old-alias matching, comparisons and protocol fields.
    public string DisplayLabel => Label switch
    {
        "账号密码登录" => PcrText.T("pcr.account.login_mode.account_password.label"),
        "从模拟器读取令牌（需 root）" => PcrText.T("pcr.account.login_mode.device_token.label"),
        _ => Label,
    };

    public string DisplayTip => Tip switch
    {
        "仅国服 Bilibili 支持账号密码登录；账号须与模拟器中的游戏一致。" => PcrText.T("pcr.account.login_mode.account_password.tip"),
        "设备令牌模式不会读取或发送已保存的账号密码；需要模拟器已开启 root 且游戏至少登录过一次。当前仅 B 服、应用宝与 OPPO 渠道服已适配读取器。" => PcrText.T("pcr.account.login_mode.device_token.tip"),
        _ => Tip,
    };
}

public sealed record PcrLabyrinthServer(string Id, string Name, IReadOnlyList<PcrLoginMode> Modes, bool Enabled, string Tip)
{
    public override string ToString() => Name;
    public bool IsEnabled => Enabled;
    public double DisplayOpacity => IsEnabled ? 1.0 : 0.42;

    // Disabled-channel tips are config data; only the display copy is translated.
    // Server names stay the original proper names.
    public string DisplayTip => Tip switch
    {
        "小米渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_xiaomi.tip"),
        "华为渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_huawei.tip"),
        "vivo 渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_vivo.tip"),
        "九游渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_aligames.tip"),
        "4399 渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_4399.tip"),
        "MuMu 渠道服尚未适配从模拟器读取令牌，暂不可选择。" => PcrText.T("pcr.account.channel.cn_mumu.tip"),
        _ => Tip,
    };
    public bool SupportsPassword => Modes.Any(mode => mode.Id == PcrAccountChannelCatalog.AccountPassword);
    public bool SupportsDeviceToken => Modes.Any(mode => mode.Id == PcrAccountChannelCatalog.DeviceToken);
    public static IReadOnlyList<PcrLabyrinthServer> All => PcrAccountChannelCatalog.Channels;
}

// The same channels.json is loaded by pcr_maa.device_token; the GUI embeds it as
// a resource so dropdowns, enabled state and tooltips are rendered from config.
public static class PcrAccountChannelCatalog
{
    public const string AccountPassword = "account_password";
    public const string DeviceToken = "device_token";
    private sealed record Catalog(IReadOnlyList<PcrLoginMode> Modes, IReadOnlyList<PcrLabyrinthServer> Channels);
    private static readonly Lazy<Catalog> Loaded = new(Load);
    public static IReadOnlyList<PcrLoginMode> Modes => Loaded.Value.Modes;
    public static IReadOnlyList<PcrLabyrinthServer> Channels => Loaded.Value.Channels;
    public static PcrLabyrinthServer? Find(string id) => Channels.FirstOrDefault(channel => channel.Id == id);

    private static Catalog Load()
    {
        using var stream = typeof(PcrAccountChannelCatalog).Assembly
            .GetManifestResourceStream("MFAAvalonia.Pcr.AccountChannels.json")
            ?? throw new InvalidOperationException("内置账号渠道配置缺失，请重新解压完整程序包。");
        using var reader = new StreamReader(stream, Encoding.UTF8);
        var root = JObject.Parse(reader.ReadToEnd(), new JsonLoadSettings {
            DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if ((int?)root["schema_version"] != 1
            || root.Properties().Any(property => property.Name is not ("schema_version" or "modes" or "channels"))
            || root["modes"] is not JArray modeRows || root["channels"] is not JArray channelRows)
            throw new InvalidOperationException("内置账号渠道配置格式或版本无效。");
        string Text(JObject row, string name) => row[name]?.Type == JTokenType.String
            && !string.IsNullOrWhiteSpace((string?)row[name]) ? (string)row[name]!
            : throw new InvalidOperationException("内置账号渠道字段无效：" + name);
        var modes = modeRows.Select(row => {
            if (row is not JObject value
                || value.Properties().Any(property => property.Name is not ("id" or "label" or "tip")))
                throw new InvalidOperationException("内置登录方式配置无效。");
            return new PcrLoginMode(Text(value, "id"), Text(value, "label"), Text(value, "tip"));
        }).ToArray();
        if (modes.Length != 2 || modes.Select(mode => mode.Id).Distinct().Count() != 2
            || modes.Any(mode => mode.Id != AccountPassword && mode.Id != DeviceToken))
            throw new InvalidOperationException("内置登录方式配置缺失、重复或不受支持。");
        var byMode = modes.ToDictionary(mode => mode.Id);
        var channels = channelRows.Select(row => {
            if (row is not JObject value
                || value.Properties().Any(property => property.Name is not ("id" or "label" or "enabled" or "modes" or "tip"))
                || value["enabled"]?.Type != JTokenType.Boolean || value["modes"] is not JArray modeIds
                || value["tip"]?.Type is not (null or JTokenType.String))
                throw new InvalidOperationException("内置账号渠道项配置无效。");
            var selected = modeIds.Select(token => token.Type == JTokenType.String
                && byMode.TryGetValue((string)token!, out var mode) ? mode
                : throw new InvalidOperationException("内置账号渠道引用了未知登录方式。")).ToArray();
            if (selected.Length == 0 || selected.Select(mode => mode.Id).Distinct().Count() != selected.Length)
                throw new InvalidOperationException("内置账号渠道的登录方式为空或重复。");
            var enabled = value.Value<bool>("enabled");
            var tip = value["tip"]?.Type == JTokenType.String ? (string?)value["tip"] ?? "" : "";
            if (!enabled && string.IsNullOrWhiteSpace(tip))
                throw new InvalidOperationException("不可选择的账号渠道必须提供提示。");
            return new PcrLabyrinthServer(Text(value, "id"), Text(value, "label"),
                Array.AsReadOnly(selected), enabled, tip);
        }).ToArray();
        if (channels.Length == 0 || channels.Select(channel => channel.Id).Distinct().Count() != channels.Length)
            throw new InvalidOperationException("内置账号渠道配置为空或重复。");
        // Enabled channels always render first; disabled ones keep their config order below.
        var ordered = channels.OrderByDescending(channel => channel.Enabled).ToArray();
        return new Catalog(Array.AsReadOnly(modes), Array.AsReadOnly(ordered));
    }
}
