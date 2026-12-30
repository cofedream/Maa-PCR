using Avalonia.Collections;
using CommunityToolkit.Mvvm.ComponentModel;
using MaaFramework.Binding;
using MFAAvalonia.Configuration;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper;
using MFAAvalonia.Helper.Converters;
using MFAAvalonia.ViewModels.Other;
using MFAAvalonia.ViewModels.Windows;
using Newtonsoft.Json;
using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using MFAAvalonia.Pcr;

#if WINDOWS
using SharpDX;
using SharpDX.DXGI;
#endif

namespace MFAAvalonia.ViewModels.UsersControls.Settings;

public partial class PerformanceUserControlModel : ViewModelBase
{
    private bool _gpuInitCompleted;
    private readonly LocalizationViewModel<GpuDeviceOption> webGpuChoice = new() { Name = PcrText.T("pcr.performance_user_control_model.performance_user_control_model") };
    public IEnumerable<LocalizationViewModel<GpuDeviceOption>> InferenceOptions => GpuOptions.Append(webGpuChoice);
    public LocalizationViewModel<GpuDeviceOption>? InferenceOption
    {
        get => UseWebGpu ? webGpuChoice : GpuOptions.ElementAtOrDefault(GpuIndex);
        set
        {
            if (value == null || value == InferenceOption) return;
            if (value == webGpuChoice) { UseWebGpu = true; return; }
            var index = GpuOptions.IndexOf(value);
            if (index < 0) return;
            UseWebGpu = false;
            GpuIndex = index;
        }
    }

    [ObservableProperty, NotifyPropertyChangedFor(nameof(InferenceOption))]
    private bool useWebGpu = ReadWebGpuPreference();
    private const string WebGpuKey = "PcrUseWebGpu";

    internal static bool ReadWebGpuPreference()
    {
        var saved = GlobalConfiguration.GetValue(WebGpuKey);
        if (saved.Length != 0) return bool.TryParse(saved, out var enabled) && enabled;
        var legacy = InstanceConfiguration.ReadValueFromFile("pcr-labyrinth-v1", PcrLabyrinthSettings.Key);
        if (legacy.Length == 0) return false;
        try
        {
            if (JObject.Parse(legacy)["use_webgpu"] is JValue { Type: JTokenType.Boolean } previous)
            {
                var value = previous.Value<bool>();
                GlobalConfiguration.SetValue(WebGpuKey, value.ToString());
                return value;
            }
        }
        catch (JsonException) { /* An unreadable old profile must not override the default. */ }
        return false;
    }

    partial void OnUseWebGpuChanged(bool value) => GlobalConfiguration.SetValue(WebGpuKey, value.ToString());

    private const string MuMuCaptureKey = "PcrUseMuMuCapture";
    [ObservableProperty]
    private bool useMuMuCapture = ReadMuMuCapturePreference();

    internal static bool ReadMuMuCapturePreference() =>
        bool.TryParse(GlobalConfiguration.GetValue(MuMuCaptureKey), out var value) && value;

    partial void OnUseMuMuCaptureChanged(bool value) =>
        GlobalConfiguration.SetValue(MuMuCaptureKey, value.ToString());

    protected override void Initialize()
    {
        _gpuInitCompleted = false;
        GpuOption = GpuOptions[GpuIndex].Other;
        _gpuInitCompleted = true;
        GpuOptions.CollectionChanged += (_, _) =>
        {
            OnPropertyChanged(nameof(InferenceOptions));
            OnPropertyChanged(nameof(InferenceOption));
        };
        base.Initialize();
    }
    //禁用切换GPU
    [ObservableProperty] public bool _isDirectMLSupported = false;

    [ObservableProperty] private bool _useDirectML = ConfigurationManager.Current.GetValue(ConfigurationKeys.UseDirectML, false);

    public class DirectMLAdapterInfo
    {
        public int AdapterId { get; set; } // 与EnumAdapters1索引一致
        public string AdapterName { get; set; }
        public bool IsDirectMLCompatible { get; set; }
    }

#if WINDOWS
    public List<DirectMLAdapterInfo> GetCompatibleAdapters()
    {
        var adapters = new List<DirectMLAdapterInfo>();
        using (var factory = new Factory1())
        {
            for (int index = 0; index < factory.GetAdapterCount1(); index++)
            {
                try
                {
                    using (var adapter = factory.GetAdapter1(index))
                    {
                        var desc = adapter.Description1;
                        // 关键：检查适配器是否支持Direct3D 12（DirectML必要条件）
                        var isD3D12Supported = adapter.IsInterfaceSupported<SharpDX.Direct3D12.Device>();

                        adapters.Add(new DirectMLAdapterInfo
                        {
                            AdapterId = index,
                            AdapterName = desc.Description.Trim(),
                            IsDirectMLCompatible = isD3D12Supported
                        });
                    }
                }
                catch (SharpDXException) { continue; } // 跳过无法查询的适配器
            }
        }
        if (!IsDirectMLSupported)
            adapters = [];
        return adapters;
    }
#endif
    partial void OnUseDirectMLChanged(bool value) => HandlePropertyChanged(ConfigurationKeys.UseDirectML, value, (v) =>
    {
        if (!IsDirectMLSupported)
            return;
        if (v)
        {
#if WINDOWS
            if (GpuOptions.Count == 2)
            {
                var gpus = new List<LocalizationViewModel<GpuDeviceOption>>();

                var adapters = GetCompatibleAdapters();
                foreach (var adapter in adapters)
                {
                    gpus.Add(new LocalizationViewModel<GpuDeviceOption>(adapter.AdapterName)
                    {
                        Other = new GpuDeviceOption(adapter)
                    });
                }
                GpuOptions.InsertRange(1, gpus);
                ConfigurationManager.Current.SetValue(ConfigurationKeys.GPUs, GpuOptions);
                MaaProcessorManager.Instance.Current.SetTasker();
            }
#endif
        }
        else
        {
            if (GpuOptions.Count != 2)
            {
                if (GpuIndex == GpuOptions.Count - 1)
                {
                    GpuIndex = 1;
                }
                if (GpuIndex > 0 && GpuIndex < GpuOptions.Count - 1)
                {
                    GpuIndex = 0;
                    MaaProcessorManager.Instance.Current.SetTasker();
                }
                while (GpuOptions.Count > 2)
                {
                    GpuOptions.RemoveAt(1);
                }

                ConfigurationManager.Current.SetValue(ConfigurationKeys.GPUs, GpuOptions);
            }
        }

    });

    [ObservableProperty] private bool _preventSleep = ConfigurationManager.Current.GetValue(ConfigurationKeys.PreventSleep, false);

    partial void OnPreventSleepChanged(bool value) => HandlePropertyChanged(ConfigurationKeys.PreventSleep, value, (v) =>
    {
        SystemSleepHelper.ApplyPreventSleep(v);
    });

    public bool IsWindows => OperatingSystem.IsWindows();

    public class GpuDeviceOption
    {
        public static GpuDeviceOption Auto = new(InferenceDevice.Auto);
        public static GpuDeviceOption CPU = new(InferenceDevice.CPU);
        public static GpuDeviceOption GPU0 = new(InferenceDevice.GPU0);
        public static GpuDeviceOption GPU1 = new(InferenceDevice.GPU1);
        public GpuDeviceOption()
        {

        }
        public GpuDeviceOption(InferenceDevice device)
        {
            Device = device;
            IsDirectML = false;
        }
        public GpuDeviceOption(DirectMLAdapterInfo adapter)
        {
            Adapter = adapter;
            IsDirectML = true;
        }
        public InferenceDevice Device;
        public DirectMLAdapterInfo Adapter;
        public bool IsDirectML;
    }

    [ObservableProperty] private AvaloniaList<LocalizationViewModel<GpuDeviceOption>> _gpuOptions =
    [
        new("GpuOptionAuto")
        {
            Other = GpuDeviceOption.Auto,
        },
        new("GpuOptionDisable")
        {
            Other = GpuDeviceOption.CPU
        }
    ];
    // ConfigurationManager.Current.GetValue(ConfigurationKeys.GPUs, new AvaloniaList<LocalizationViewModel<GpuDeviceOption>>
    // {
    //     new("GpuOptionAuto")
    //     {
    //         Other = GpuDeviceOption.Auto,
    //     },
    //     new("GpuOptionDisable")
    //     {
    //         Other = GpuDeviceOption.CPU
    //     }
    // }, null, new UniversalEnumConverter<InferenceDevice>());

    partial void OnGpuOptionsChanged(AvaloniaList<LocalizationViewModel<GpuDeviceOption>> value) => HandlePropertyChanged(ConfigurationKeys.GPUs, value);

    [ObservableProperty, NotifyPropertyChangedFor(nameof(InferenceOption))] private int _gpuIndex = ConfigurationManager.Current.GetValue(ConfigurationKeys.GPUOption, 0);
    partial void OnGpuIndexChanged(int value) => HandlePropertyChanged(ConfigurationKeys.GPUOption, value, () =>
    {
        GpuOption = GpuOptions[value].Other;
    });

    [ObservableProperty] private GpuDeviceOption? _gpuOption;

    partial void OnGpuOptionChanged(GpuDeviceOption? value)
    {
        if (!_gpuInitCompleted || UseWebGpu)
        {
            return;
        }

        if (!Instances.IsResolved<RootViewModel>())
        {
            DispatcherHelper.PostOnMainThread(() =>
            {
                if (_gpuInitCompleted && !UseWebGpu && Instances.IsResolved<RootViewModel>())
                {
                    ChangeGpuOption(MaaProcessorManager.Instance.Current.MaaTasker?.Resource, value);
                    MaaProcessorManager.Instance.Current.SetTasker();
                }
            });
            return;
        }

        ChangeGpuOption(MaaProcessorManager.Instance.Current.MaaTasker?.Resource, value);
        MaaProcessorManager.Instance.Current.SetTasker();
    }

    public MaaResource CreateInferenceResource(IReadOnlyList<string> paths)
    {
        if (!UseWebGpu)
        {
            var (provider, device) = DeviceSelection(GpuOption);
            return LoadInferenceResource(paths, provider, device);
        }
        // The bundled native 5.16.1 ABI defines WebGPU as 5. The managed 5.10 enum predates it.
        const InferenceExecutionProvider webGpu = (InferenceExecutionProvider)5;
        try { return LoadInferenceResource(paths, webGpu, (int)InferenceDevice.Auto); }
        catch (Exception ex)
        {
            LoggerHelper.Warning($"WebGPU 资源初始化失败，本次任务改用 CPU：{ex.Message}");
            return LoadInferenceResource(paths, InferenceExecutionProvider.CPU, (int)InferenceDevice.CPU);
        }
    }

    private static (InferenceExecutionProvider, int) DeviceSelection(GpuDeviceOption? option)
    {
        if (option is { IsDirectML: true })
            return (InferenceExecutionProvider.DirectML, option.Adapter.AdapterId);
        var device = option?.Device ?? InferenceDevice.Auto;
        return (device == InferenceDevice.CPU ? InferenceExecutionProvider.CPU : InferenceExecutionProvider.Auto, (int)device);
    }

    private static MaaResource LoadInferenceResource(IReadOnlyList<string> paths, InferenceExecutionProvider provider, int device)
    {
        var resource = new MaaResource();
        try
        {
            if (!resource.SetOption_InferenceExecutionProvider(provider) || !resource.SetOption_InferenceDevice(device))
                throw new InvalidOperationException("识别设备初始化失败");
            foreach (var path in paths)
                if (resource.AppendBundle(path).Wait() != MaaJobStatus.Succeeded)
                    throw new InvalidOperationException($"识别资源加载失败：{path}");
            return resource;
        }
        catch { resource.Dispose(); throw; }
    }

    public void ChangeGpuOption(MaaResource? resource, GpuDeviceOption? option)
    {
        if (resource == null || option == null) return;
        var (provider, device) = DeviceSelection(option);
        var applied = resource.SetOption_InferenceExecutionProvider(provider) && resource.SetOption_InferenceDevice(device);
        LoggerHelper.Info($"设置识别设备 {provider}：{(applied ? "成功" : "失败")}");
    }
}
