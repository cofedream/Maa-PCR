using System;
using System.Collections.Generic;
using System.IO;

namespace MFAAvalonia.Pcr;

/// <summary>Business files and interpreter belonging to this app or its development checkout.</summary>
public static class PcrRuntimePaths
{
    public static string ResolveRepository(string appDirectory)
    {
        var home = Path.GetFullPath(appDirectory);
        var binding = Path.Combine(home, "pcr-repository.txt");
        var root = home;
        if (File.Exists(binding))
        {
            var value = File.ReadAllText(binding).Trim();
            if (string.IsNullOrWhiteSpace(value))
                throw new InvalidOperationException("Maa PCR 启动目录配置为空，请重新解压完整程序包。");
            // A relative binding belongs to the executable, regardless of the shortcut's cwd.
            root = Path.GetFullPath(value, home);
        }
        foreach (var file in new[] { "scripts/validate-alpha-config.py", "scripts/start-alpha-owned-agent.py", "src/pcr_maa/agent_entry.py" })
            if (!File.Exists(Path.Combine(root, file)))
                throw new InvalidOperationException("Maa PCR 程序文件不完整，请重新解压完整程序包。缺少：" + file);
        return root;
    }

    /// <summary>Android agent binaries ship once inside the locked maaagentbinary wheel.</summary>
    public static string ResolveMaaAgentBinaryDirectory(string appDirectory)
    {
        var home = Path.GetFullPath(appDirectory);
        var bundled = Path.Combine(home, "runtime", "python", "Lib", "site-packages", "MaaAgentBinary");
        if (Directory.Exists(bundled)) return bundled;
        var legacy = Path.Combine(home, "libs", "MaaAgentBinary");
        return Directory.Exists(legacy) ? legacy : bundled;
    }

    /// <summary>业务数据所在目录：开发模式取自 pcr-repository.txt，打包模式就是安装目录。
    /// 不校验程序完整性，也不抛异常：导出/清理这类只读场景需要即使程序不完整也能定位。</summary>
    public static string ResolveDataRepository(string appDirectory)
    {
        var home = Path.GetFullPath(appDirectory);
        try
        {
            var binding = Path.Combine(home, "pcr-repository.txt");
            if (!File.Exists(binding)) return home;
            var value = File.ReadAllText(binding).Trim();
            return string.IsNullOrWhiteSpace(value) ? home : Path.GetFullPath(value, home);
        }
        catch
        {
            return home;
        }
    }

    // A interrupted update may leave mixed program files. Only its updater or
    // explicit backup restoration can resolve this marker; Start never removes it.
    internal static void RequireUpdateComplete(string appDirectory, string repository)
    {
        foreach (var directory in new[] { appDirectory, repository })
        {
            if (string.IsNullOrWhiteSpace(directory)) continue;
            var marker = Path.Combine(Path.GetFullPath(directory), ".runtime", "player-maintenance", "update-in-progress.json");
            if (File.Exists(marker) || Directory.Exists(marker))
                throw new InvalidOperationException("程序更新尚未完成，请按更新备份恢复程序；保留设置和账本。[player_update_incomplete]");
        }
    }

    public static void RemoveEmptyLegacyMaaMetadata(string appDirectory, string repository)
    {
        var root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(appDirectory));
        if (!string.Equals(root, Path.TrimEndingDirectorySeparator(Path.GetFullPath(repository)), StringComparison.OrdinalIgnoreCase)
            || !File.Exists(Path.Combine(root, "package-manifest.json"))) return;

        var sitePackages = Path.Combine(root, "runtime", "python", "Lib", "site-packages");
        // Old updaters remove the files but leave empty dist-info directories.
        // Python can discover those before the new package and report no version.
        RemoveEmptyMetadata(root, sitePackages, "maafw", "5.16.1");
        RemoveEmptyMetadata(root, sitePackages, "pcr_data", "0.4.0");
    }

    private static void RemoveEmptyMetadata(string root, string sitePackages, string package, string currentVersion)
    {
        var current = Path.Combine(sitePackages, package + "-" + currentVersion + ".dist-info", "METADATA");
        if (!File.Exists(current)) return;
        var currentParts = ParseMetadataVersion(currentVersion);
        if (currentParts == null) return;

        var prefix = package + "-";
        const string suffix = ".dist-info";
        try
        {
            RequireUpdateComplete(root, root);
            var volume = Path.GetPathRoot(root)!;
            // Refuse linked ancestors before enumerating or touching any legacy metadata.
            if (!PcrLogFiles.IsRegularPath(volume, current)
                || !Directory.Exists(sitePackages) || !PcrLogFiles.IsRegularPath(volume, sitePackages)) return;
            var candidates = new List<string>(Directory.EnumerateDirectories(sitePackages));
            foreach (var legacy in candidates)
            {
                var name = Path.GetFileName(legacy);
                if (!name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)
                    || !name.EndsWith(suffix, StringComparison.OrdinalIgnoreCase)
                    || name.Length <= prefix.Length + suffix.Length) continue;
                var version = ParseMetadataVersion(name.Substring(prefix.Length, name.Length - prefix.Length - suffix.Length));
                if (version == null || !IsOlderVersion(version, currentParts)) continue;
                try
                {
                    RemoveEmptyDirectoryTree(volume, legacy);
                }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException)
                {
                    // A busy or changed tree is preserved instead of being partially removed.
                }
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException)
        {
            // Marker, replacement or discovery checks fail closed before anything is deleted.
        }
    }

    // Only the repository's plain three-part numeric versions are recognized.
    private static int[]? ParseMetadataVersion(string text)
    {
        var parts = text.Split('.');
        if (parts.Length != 3) return null;
        var version = new int[3];
        for (var index = 0; index < parts.Length; index++)
        {
            var part = parts[index];
            if (part.Length == 0 || part.Length > 1 && part[0] == '0') return null;
            foreach (var character in part)
                if (character < '0' || character > '9') return null;
            if (!int.TryParse(part, out version[index])) return null;
        }
        return version;
    }

    private static bool IsOlderVersion(int[] candidate, int[] current)
    {
        for (var index = 0; index < candidate.Length; index++)
            if (candidate[index] != current[index]) return candidate[index] < current[index];
        return false;
    }

    private static void RemoveEmptyDirectoryTree(string volume, string legacy)
    {
        if (!PcrLogFiles.IsRegularPath(volume, legacy)) return;
        var pending = new Stack<string>();
        var directories = new List<string>();
        pending.Push(legacy);
        while (pending.Count != 0)
        {
            var directory = pending.Pop();
            if (!PcrLogFiles.IsRegularPath(volume, directory)) return;
            if (!IsRealDirectory(directory)) return;
            directories.Add(directory);
            foreach (var entry in Directory.EnumerateFileSystemEntries(directory))
            {
                if (!IsRealDirectory(entry)) return;
                pending.Push(entry);
            }
        }

        var removed = new List<string>();
        try
        {
            for (var index = directories.Count - 1; index >= 0; index--)
            {
                Directory.Delete(directories[index]);
                removed.Add(directories[index]);
            }
        }
        catch
        {
            // Recreate empty directories if a concurrent change interrupts the walk.
            for (var index = removed.Count - 1; index >= 0; index--)
            {
                try { Directory.CreateDirectory(removed[index]); }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException)
                {
                }
            }
            throw;
        }
    }

    private static bool IsRealDirectory(string path)
    {
        var attributes = File.GetAttributes(path);
        return (attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) == FileAttributes.Directory;
    }

    public static string ResolvePython(string repository)
    {
        var root = Path.GetFullPath(repository);
        var bundled = Path.Combine(root, "runtime", "python", "python.exe");
        if (File.Exists(bundled)) return bundled;
        var development = Path.Combine(root, ".venv", "Scripts", "python.exe");
        if (File.Exists(development)) return development;
        throw new InvalidOperationException("Maa PCR 的 Python 运行环境缺失，请重新解压完整程序包。");
    }
}
