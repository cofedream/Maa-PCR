using System;
using Avalonia.Markup.Xaml;

namespace MFAAvalonia.Pcr;

/// <summary>
/// axaml 标记扩展：<c>xmlns:pcr="using:MFAAvalonia.Pcr"</c> 后写
/// <c>Text="{pcr:T '简体原文'}"</c>，通过 <see cref="PcrText.T"/> 取当前语言的译文。
/// 可选 <c>Argument</c> 填入原文里的 <c>{0}</c> 占位符。
/// </summary>
public class PcrTextExtension : MarkupExtension
{
    public PcrTextExtension()
    {
    }

    public PcrTextExtension(string source)
    {
        Source = source;
    }

    /// <summary>简体中文原文，也是查词表的键。</summary>
    public string Source { get; set; } = string.Empty;

    /// <summary>可选格式化参数，对应原文里的 <c>{0}</c>。</summary>
    public object? Argument { get; set; }

    public override object ProvideValue(IServiceProvider serviceProvider) =>
        Argument is null ? PcrText.T(Source ?? string.Empty) : PcrText.T(Source ?? string.Empty, Argument);
}

/// <summary>
/// XAML 按 <c>T</c> 或 <c>TExtension</c> 查找标记扩展：提供 <c>TExtension</c> 让
/// <c>{pcr:T '原文'}</c> 生效（<c>{pcr:PcrText '原文'}</c> 对应 <see cref="PcrTextExtension"/>）。
/// </summary>
public class TExtension : PcrTextExtension
{
    public TExtension()
    {
    }

    public TExtension(string source) : base(source)
    {
    }
}
