using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Threading;
using MaaFramework.Binding;
using MFAAvalonia;
using MFAAvalonia.Helper;
using MFAAvalonia.ViewModels.Windows;
using Newtonsoft.Json;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace MFAAvalonia.Desktop;

sealed class Program
{
    /// <summary>
    /// 主窗口关闭后的强制退出超时时间（毫秒）
    /// </summary>
    private const int ForceExitTimeoutMs = 5000;

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int MessageBox(IntPtr hWnd, string lpText, string lpCaption, uint uType);

    [STAThread]
    public static void Main(string[] args)
    {
        // Information-only arguments return before configuration, ownership or device setup.
        if (args.Length == 1 && args[0] == "--help")
        {
            Console.OutputEncoding = Encoding.UTF8;
            Console.WriteLine("Maa PCR（测试候选）\n打开程序，设置设备和任务，设置自动保存，然后点击开始。\n参数：--help 查看说明；--identify 显示程序标识。");
            return;
        }
        if (args.Length == 1 && args[0] == "--identify")
        {
            Console.Write("MFAAvalonia");
            return;
        }
        // An updater restart is a normal UI launch, never a task or device grant.
        if (args.Length == 1 && args[0] == "--pcr-after-update") args = Array.Empty<string>();
        var repository = MFAAvalonia.Pcr.PcrRuntimePaths.ResolveRepository(AppContext.BaseDirectory);
        var diagnostic = MFAAvalonia.Pcr.PcrFormalPreflight.Configure(args, repository);
        if (args.Length != 0 && !diagnostic) throw new InvalidOperationException("PCR Alpha accepts no auto-start or device arguments");
        var executablePath = Environment.ProcessPath ?? Path.Combine(AppContext.BaseDirectory, "MFAAvalonia.exe");
        var instanceKey = AppRuntime.CreateInstanceKey(executablePath);
        using var productMutex = new System.Threading.Mutex(true,
            MFAAvalonia.Pcr.PcrFormalPreflight.SettingsOnly ? "PCRAlphaV1.PlayerSettingsDiagnostic" : "PCRAlphaV1.FixedDeviceOwner", out var ownsMutex);
        if (!ownsMutex)
        {
            if (!diagnostic) AppRuntime.TryForwardActivation(instanceKey);
            return;
        }
        if (!diagnostic)
        {
            MFAAvalonia.Pcr.PcrRuntimePaths.RemoveEmptyLegacyMaaMetadata(AppContext.BaseDirectory, repository);
            MFAAvalonia.Pcr.PcrAlphaOwner.Install(repository);
        }
        if (diagnostic) args = Array.Empty<string>(); // never forward diagnostic flags as launch commands
        // 快速识别参数：用于更新时判断该可执行文件是否为 MFAAvalonia
        if (args.Length > 0 && args[0] == "--identify")
        {
            Console.Write("MFAAvalonia");
            return;
        }

        if (AppRuntime.IsHelpRequested(args))
        {
            Console.Write(AppRuntime.GetHelpText(Environment.ProcessPath));
            return;
        }

        try
        {
            AppRuntime.Initialize(args, instanceKey);
            if (!AppRuntime.IsNewInstance)
            {
                if (!diagnostic) AppRuntime.TryForwardLaunchCommand();
                AppRuntime.ReleaseMutex();
                return;
            }
            TelemetryService.InitializeBootstrapFromInterface(AppContext.BaseDirectory);

            CheckSkiaAvailability();

            if (IsRunningInTemp())
            {
                App.IsTempDirMode = true;
            }

            LoggerHelper.InitializeLogger();
            Directory.SetCurrentDirectory(AppContext.BaseDirectory);
            if (!diagnostic) PendingUpdateDeletionHelper.ProcessPendingDirectories();
#if DEBUG
            // Debug must load freshly built managed assemblies from the output root.
            // Falling back to libs can silently run stale Markdown/UI binaries.
            PrivatePathHelper.SetupNativeLibraryResolver(enableManagedLibraryResolver: false);
#else
            // RID builds require native libraries beside the executable.
            // Keep installed files intact and let the dependency manifest select them.
            PrivatePathHelper.SetupNativeLibraryResolver();
#endif

            List<string> resultDirectories = new();

            string baseDirectory = AppContext.BaseDirectory;

            void AddMaaNativeDirectory(string directory, bool requireArchitectureMatch)
            {
                if (string.IsNullOrWhiteSpace(directory) || !Directory.Exists(directory))
                {
                    return;
                }
                if (requireArchitectureMatch && !directory.Contains(VersionChecker.GetNormalizedArchitecture(), StringComparison.OrdinalIgnoreCase))
                {
                    return;
                }
                if (!resultDirectories.Exists(existing => string.Equals(existing, directory, StringComparison.OrdinalIgnoreCase)))
                {
                    resultDirectories.Add(directory);
                }
            }

            // Packaged players ship a single locked Maa distribution inside the Python wheel.
            string bundledMaaDirectory = Path.Combine(
                baseDirectory, "runtime", "python", "Lib", "site-packages", "maa", "bin");
            if (File.Exists(Path.Combine(bundledMaaDirectory, "MaaFramework.dll")))
            {
                if (OperatingSystem.IsWindows())
                {
                    LoadBundledVisualCppRuntime(baseDirectory);
                }
                AddMaaNativeDirectory(bundledMaaDirectory, requireArchitectureMatch: false);
            }

            // Development builds still use the NuGet runtime directory published by the GUI project.
            string runtimesPath = Path.Combine(baseDirectory, "runtimes");
            if (Directory.Exists(runtimesPath))
            {
                var maaFiles = Directory.EnumerateFiles(
                    runtimesPath,
                    "*MaaFramework*",
                    SearchOption.AllDirectories
                );

                foreach (var filePath in maaFiles)
                {
                    var fileDirectory = Path.GetDirectoryName(filePath) ?? string.Empty;
                    AddMaaNativeDirectory(fileDirectory, requireArchitectureMatch: true);
                }
            }

            if (resultDirectories.Count == 0)
            {
                try
                {
                    LoggerHelper.Warning("未找到 MaaFramework 运行时目录");
                }
                catch
                {
                }
            }
            else
            {
                try
                {
                    LoggerHelper.Info($"检测到 MaaFramework 运行时目录：数量={resultDirectories.Count}，路径=[{string.Join(", ", resultDirectories)}]");
                }
                catch
                {
                }
                NativeBindingContext.AppendNativeLibrarySearchPaths(resultDirectories);
            }

            try
            {
                LoggerHelper.Info($"启动参数：数量={AppRuntime.Args.Count}，内容=[{string.Join(", ", AppRuntime.Args)}]");
                LoggerHelper.Info($"程序版本：{RootViewModel.Version}");
                LoggerHelper.Info($".NET 运行时：{RuntimeInformation.FrameworkDescription}");
            }
            catch
            {
            }

            // 启动强制退出监控线程
            // 当主窗口关闭后，如果进程在指定时间内没有正常退出，则强制终止
            StartForceExitWatchdog();

            BuildAvaloniaApp()
                .StartWithClassicDesktopLifetime(args, ShutdownMode.OnMainWindowClose);

            // 主窗口已关闭，通知监控线程开始计时
            SignalMainWindowClosed();
        }
        catch (Exception e)
        {
            try
            {
                Console.Error.WriteLine($"启动失败，总异常捕获：{e}");
            }
            catch
            {
            }

            // 使用 App类的统一错误处理方法（确保只显示一次）
            App.ShowStartupErrorAndExit(e, MFAAvalonia.Pcr.PcrText.T("pcr.app.program.main"));
        }
    }

    private static void LoadBundledVisualCppRuntime(string baseDirectory)
    {
        // Loading Maa by full path starts dependency lookup in the wheel, not beside the EXE.
        // Preload every shipped CRT in the shared manifest's dependency order and retain it
        // for the process lifetime; partial preloads could still bind a dependency to System32.
        foreach (var library in PlayerCrtManifest.LoadOrder)
        {
            var path = Path.Combine(baseDirectory, library);
            if (!File.Exists(path))
                throw new FileNotFoundException($"Maa PCR 缺少随包运行库 {library}，请重新解压完整程序包。", path);
            _ = System.Runtime.InteropServices.NativeLibrary.Load(path);
        }
    }

    /// <summary>
    /// 用于通知监控线程主窗口已关闭的事件
    /// </summary>
    private static readonly ManualResetEventSlim MainWindowClosedEvent = new(false);

    /// <summary>
    /// 启动强制退出监控线程
    /// </summary>
    private static void StartForceExitWatchdog()
    {
        var watchdogThread = new Thread(() =>
        {
            try
            {
                // 等待主窗口关闭信号
                MainWindowClosedEvent.Wait();

                // 主窗口已关闭，开始计时
                // 等待指定时间，如果进程还没退出则强制终止
                Thread.Sleep(ForceExitTimeoutMs);

                // 如果代码执行到这里，说明进程在超时时间内没有正常退出
                try
                {
                    LoggerHelper.Warning($"进程在主窗口关闭后 {ForceExitTimeoutMs}ms 内未能正常退出，强制终止进程");
                }
                catch
                {
                    // 忽略日志错误
                }

                // 强制终止当前进程
                Environment.Exit(0);
            }
            catch
            {
                // 忽略监控线程中的任何异常
            }
        })
        {
            Name = "ForceExitWatchdog",
            IsBackground = true, // 设置为后台线程，这样如果主线程正常退出，此线程也会自动终止
            Priority = ThreadPriority.BelowNormal
        };

        watchdogThread.Start();
    }

    /// <summary>
    /// 通知监控线程主窗口已关闭
    /// </summary>
    private static void SignalMainWindowClosed()
    {
        MainWindowClosedEvent.Set();
    }

    private static void CheckSkiaAvailability()
    {
        try
        {
            // 尝试访问 SkiaSharp 类型以触发潜在的 DllNotFoundException
            // Accessing static property might trigger type initializer
            var test = SkiaSharp.SKImageInfo.Empty;
        }
        catch (Exception e)
        {
            try
            {
                LoggerHelper.Error($"SkiaSharp 依赖检测失败：{e.Message}", e);
                if (OperatingSystem.IsWindows())
                {
                    MessageBox(IntPtr.Zero,
                        MFAAvalonia.Pcr.PcrText.T("pcr.app.program.check_skia_availability", e.Message, e.InnerException?.Message),
                        MFAAvalonia.Pcr.PcrText.T("pcr.app.program.check_skia_availability_2"),
                        0x10); // MB_ICONERROR
                }
                else
                {
                    Console.Error.WriteLine("Critical Error: SkiaSharp dependency missing.");
                    Console.Error.WriteLine(e);
                }
            }
            catch
            {
                // Ignore errors during error reporting
            }
            Environment.Exit(1);
        }
    }

    public static AppBuilder BuildAvaloniaApp()
    {
        return AppBuilder.Configure<App>()
            .UsePlatformDetect()
            .WithInterFont()
            .LogToTrace();
    }

    private static bool IsRunningInTemp()
    {
        try
        {
            var tempPath = Path.GetTempPath();
            var currentPath = AppContext.BaseDirectory;

            if (string.IsNullOrEmpty(tempPath) || string.IsNullOrEmpty(currentPath))
            {
                return false;
            }

            // Normalize paths
            tempPath = Path.GetFullPath(tempPath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            currentPath = Path.GetFullPath(currentPath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);

            return currentPath.StartsWith(tempPath, StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }
}
