using System;
using Avalonia.Markup.Xaml;

namespace MFAAvalonia.Pcr;

/// <summary>
/// axaml 标记扩展：<c>xmlns:pcr="using:MFAAvalonia.Pcr"</c> 后写
/// <c>Text="{pcr:T 'message.key'}"</c>，通过 <see cref="PcrText.T"/> 取当前语言的译文。
/// 可选 <c>Argument</c> 填入文案里的 <c>{0}</c> 占位符。
/// </summary>
public class PcrTextExtension : MarkupExtension
{
    public PcrTextExtension()
    {
    }

    public PcrTextExtension(string key)
    {
        Key = key;
    }

    /// <summary>稳定 messageKey（对应 assets/i18n/*.json 的键）。</summary>
    public string Key { get; set; } = string.Empty;

    /// <summary>可选格式化参数，对应文案里的 <c>{0}</c>。</summary>
    public object? Argument { get; set; }

    public override object ProvideValue(IServiceProvider serviceProvider) =>
        Argument is null ? PcrText.T(Key ?? string.Empty) : PcrText.T(Key ?? string.Empty, Argument);
}

/// <summary>
/// XAML 按 <c>T</c> 或 <c>TExtension</c> 查找标记扩展：提供 <c>TExtension</c> 让
/// <c>{pcr:T 'message.key'}</c> 生效（<c>{pcr:PcrText 'message.key'}</c> 对应 <see cref="PcrTextExtension"/>）。
/// </summary>
public class TExtension : PcrTextExtension
{
    public TExtension()
    {
    }

    public TExtension(string key) : base(key)
    {
    }
}
