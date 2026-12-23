using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

namespace MFAAvalonia.Helper;

public static class PlayerCrtManifest
{
    private const string ResourceName = "MFAAvalonia.PlayerCrtOrder.txt";

    public static IReadOnlyList<string> LoadOrder { get; } = Load();

    private static IReadOnlyList<string> Load()
    {
        using var stream = typeof(PlayerCrtManifest).Assembly.GetManifestResourceStream(ResourceName)
            ?? throw new InvalidOperationException("内置 VC++ 运行库清单缺失，请重新构建程序。");
        using var reader = new StreamReader(stream, Encoding.UTF8);
        var order = new List<string>();
        string? line;
        while ((line = reader.ReadLine()) is not null)
        {
            var name = line.Trim();
            if (name.Length == 0 || name.StartsWith("#", StringComparison.Ordinal))
                continue;
            if (!name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)
                || name.IndexOfAny([Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar]) >= 0
                || order.Contains(name, StringComparer.OrdinalIgnoreCase))
                throw new InvalidOperationException("内置 VC++ 运行库清单无效：" + name);
            order.Add(name);
        }
        return order.Count > 0
            ? order.AsReadOnly()
            : throw new InvalidOperationException("内置 VC++ 运行库清单为空，请重新构建程序。");
    }
}
