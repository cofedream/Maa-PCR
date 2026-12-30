using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Media;
using MaaFramework.Binding;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper;
using MFAAvalonia.Utilities;
using MFAAvalonia.ViewModels.Pages;
using MFAAvalonia.ViewModels.UsersControls;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// Shares the start boundary with daily execution. The private Job remains owned
// through Stop and failed cleanup; editability returns only after verified exit.
internal static class PcrLabyrinthOwner
{
    private sealed class Run(TaskQueueViewModel vm) {
        internal readonly TaskQueueViewModel ViewModel = vm;
        internal bool FastCapture { get; init; }
        internal readonly CancellationTokenSource Cancel = new();
        internal readonly TaskCompletionSource Completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal PcrWindowsChild? Child;
    }
    private static Run? current;
    internal static bool IsActive => Volatile.Read(ref current) != null;
    internal static TimeSpan? StartupWait(string? stage) => stage switch {
        "validating" or "dependencies" or "adapters" or "local_cache"=>TimeSpan.FromSeconds(30),
        "ledger"=>TimeSpan.FromSeconds(120),
        // The optional ADB probe has its own 30-second budget. Once the local
        // setting is being changed, allow the bounded commands and readback to finish.
        "token_probe"=>TimeSpan.FromSeconds(45),
        "animation_probe"=>TimeSpan.FromSeconds(45), "animation_apply"=>TimeSpan.FromSeconds(240),
        "resources" or "ocr_warmup" or "ocr_ready"=>TimeSpan.FromSeconds(120), "connecting"=>TimeSpan.FromSeconds(45),
        "authenticating"=>TimeSpan.FromSeconds(200),
        "recovering" or "retiring"=>TimeSpan.FromSeconds(120),
        "retrying"=>TimeSpan.FromSeconds(60),
        "ready" or "opening" or "handoff" or "playing" or "cleared" or "moving" or "team" or "battle" or "shop" or "reward"
            =>Timeout.InfiniteTimeSpan, _=>null };
    // Source labels are stable Simplified Chinese (diagnostic records and logs keep them);
    // StartupLabel is the display-only translation for Progress.
    private static string? StartupLabelSource(string? stage) => stage switch {
        "validating"=>"校验黎明界配置", "dependencies"=>"加载黎明界执行组件",
        "ledger"=>"核对黎明界账本", "adapters"=>"加载路线与战斗组件",
        "token_probe"=>"读取模拟器登录令牌",
        "animation_probe"=>"检查角色加入动画设置", "animation_apply"=>"更新并核对角色加入动画设置",
        "local_cache"=>"初始化本地数据库与诊断记录", "resources"=>"加载本地识别资源",
        "connecting"=>"连接所选设备", "ocr_warmup"=>"首次预热文字识别", _=>null };
    private static string? StartupLabel(string? stage) => stage switch {
        "validating"=>PcrText.T("pcr.labyrinth.owner.startup_label_2"), "dependencies"=>PcrText.T("pcr.labyrinth.owner.startup_label"),
        "ledger"=>PcrText.T("pcr.labyrinth.owner.startup_label_4"), "adapters"=>PcrText.T("pcr.labyrinth.owner.startup_label_3"),
        "token_probe"=>PcrText.T("pcr.labyrinth.owner.startup_label_5"),
        "animation_probe"=>PcrText.T("pcr.labyrinth.owner.startup_label_7"), "animation_apply"=>PcrText.T("pcr.labyrinth.owner.startup_label_6"),
        "local_cache"=>PcrText.T("pcr.labyrinth.owner.startup_label_8"), "resources"=>PcrText.T("pcr.labyrinth.owner.startup_label_9"),
        "connecting"=>PcrText.T("pcr.labyrinth.owner.startup_label_10"), "ocr_warmup"=>PcrText.T("pcr.labyrinth.owner.startup_label_11"), _=>null };
    internal static void Stop(TaskQueueViewModel vm) {
        lock (PcrProfileRunGate.StartGate) {
            if (current?.ViewModel != vm) return;
            current.Cancel.Cancel();
            vm.LabyrinthSettings.Progress = PcrText.T("pcr.labyrinth.owner.stop");
        }
    }
    internal static Task StopForExitAsync() {
        lock (PcrProfileRunGate.StartGate) {
            if (current is not { } run) return PcrLabyrinthModelSetup.StopForExitAsync();
            Stop(run.ViewModel);
            return run.Completion.Task;
        }
    }
    internal static async Task TogglePauseAsync(TaskQueueViewModel vm) {
        Run? run;
        string command;
        lock (PcrProfileRunGate.StartGate) {
            run=current;
            if (run?.ViewModel!=vm || run.Cancel.IsCancellationRequested || run.Child is not { Exited:false }
                || vm.LabyrinthSettings.PausePending) return;
            command=vm.LabyrinthSettings.IsPaused ? "resume" : "pause";
            vm.LabyrinthSettings.PausePending=true;
        }
        try {
            await run.Child.Send(new JObject { ["kind"]=command }.ToString(Formatting.None)).WaitAsync(TimeSpan.FromSeconds(2));
        } catch {
            lock (PcrProfileRunGate.StartGate) {
                if (ReferenceEquals(current,run)) {
                    vm.LabyrinthSettings.PausePending=false;
                    Stop(vm);
                }
            }
        }
    }
    // 设置卡片沿用原有文案：运行细节只进实时日志，避免设置区被运行信息淹没。
    private static string SettingsStatusFor(string? outcome) => outcome switch {
        "execution_not_qualified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for"),
        "blocked_in_flight"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_2"),
        "gateway_active_run"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_3"),
        "gateway_retry_exhausted"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_4"),
        "score_opening_below_floor"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_5"),
        "score_opening_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_6"),
        "score_time_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_7"),
        "score_ticket_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_8"),
        "score_filter_ticket_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_9"),
        "score_filter_reroll_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_10"),
        "score_filter_goals_reserved"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_11"),
        "score_filter_kept"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_12"),
        "score_reroll_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_13"),
        "score_budget_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_14"),
        "score_retire_unknown" or "score_retire_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_15"),
        "score_old_run_protected"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_16"),
        "mid_run_not_supported" or "kept_existing_run"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_17"),
        "kept_run_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_18"),
        "screen_display_focus_unknown" or "screen_display_activity_unknown"=>
            PcrText.T("pcr.labyrinth.owner.settings_status_for_19"),
        "screen_display_viewport_unknown" or "screen_display_read_failed"=>
            PcrText.T("pcr.labyrinth.owner.settings_status_for_20"),
        "opening_changed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_21"),
        "game_session_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_22"),
        "battle_model_context_changed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_23"),
        "model_selection_stopped"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_24"),
        "model_inventory_busy"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_25"),
        "model_inventory_input_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_26"),
        "model_inventory_panel_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_27"),
        "model_inventory_return_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_28"),
        "restart_retire_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_29"),
        "restart_state_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_30"),
        "restart_state_changed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_31"),
        "restart_target_mismatch"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_32"),
        "restart_records_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_33"),
        "network_or_protocol_failed" or "top_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_34"),
        "defeated"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_36"), "stopped"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_35"),
        "account_mismatch"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_37"),
        "screen_checkpoint_binding_changed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_38"),
        "screen_checkpoint_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_39"),
        "screen_pending_readback_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_40"),
        "legacy_no_pending"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_41"),
        "legacy_idle_confirmed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_42"),
        "passport_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_43"),
        "score_settlement_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_44"),
        "score_settlement_mismatch"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_45"),
        "score_final_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_46"),
        "score_final_below_minimum" or "score_restart_limit"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_47"),
        "score_final_refund_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_48"),
        "runtime_components_missing"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_49"),
        "character_data_missing"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_50"),
        "runtime_resources_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_51"),
        "runtime_ocr_preparation_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_52"),
        "channel_window_dump_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_53"),
        "channel_window_dump_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_54"),
        "controller_connection_timeout" or "controller_connection_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_55"),
        "capture_backend_display_unsupported"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_56"),
        "capture_instance_unverified"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_57"),
        "content_update_required"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_58"),
        "protocol_version_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_59"),
        "game_version_unavailable"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_60"),
        "invalid_server"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_61"),
        "channel_credentials_required"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_62"),
        "channel_credentials_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_63"),
        "device_token_adb_missing"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_64"),
        "device_token_root_unavailable"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_65"),
        "device_token_database_missing"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_66"),
        "device_token_schema_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_67"),
        "device_token_unreadable"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_68"),
        "device_token_expired"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_69"),
        "device_token_ambiguous"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_70"),
        "device_token_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_71"),
        "device_token_rejected"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_72"),
        "device_token_exchange_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_73"),
        "device_token_channel_unsupported"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_74"),
        "channel_client_close_required"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_75"),
        "login_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_76"),
        "sdk_login_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_77"),
        "manual_verification_required"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_78"),
        "captcha_cancelled" or "captcha_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_79"),
        "captcha_failed" or "captcha_rejected" or "captcha_network_failed" or "captcha_network_or_protocol_failed"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_80"),
        "captcha_response_invalid" or "captcha_proof_invalid" or "captcha_request_invalid"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_81"),
        "captcha_type_unsupported"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_82"),
        "game_session_readback_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_83"),
        "battle_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_84"),
        "role_reward_readback_unknown"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_85"),
        "sdk_login_timeout" or "protocol_login_timeout"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_86"),
        "complete"=>PcrText.T("pcr.labyrinth.owner.settings_status_for_87"),
        _=>PcrText.T("pcr.labyrinth.owner.settings_status_for_88") };

    // 实时日志里的原因：补充更具体的原因；未列出的沿用设置区文案并带上原因代码。
    private static string? SmartStopHint(string? outcome) => outcome switch {
        "mid_run_not_supported" or "kept_existing_run" => SettingsStatusFor("score_old_run_protected"),
        "kept_run_unknown" => PcrText.T("pcr.labyrinth.owner.smart_stop_hint"),
        "opening_not_matching" => SettingsStatusFor("score_filter_kept"),
        "score_opening_below_floor" or "score_opening_unverified" => SettingsStatusFor(outcome),
        "failed_max_retry" => PcrText.T("pcr.labyrinth.owner.smart_stop_hint_2"),
        "screen_display_focus_unknown" or "screen_display_activity_unknown" or "screen_display_viewport_unknown" or "screen_display_read_failed"
            => PcrText.T("pcr.labyrinth.owner.smart_stop_hint_3"),
        "restart_retire_unknown" => SettingsStatusFor("score_retire_unknown"),
        _ => null
    };

    private static string StatusFor(string? outcome) => outcome switch {
        "opening_not_matching"=>PcrText.T("pcr.labyrinth.owner.status_for"),
        "reroll_attempt_limit"=>PcrText.T("pcr.labyrinth.owner.status_for_2"),
        "reroll_time_limit"=>PcrText.T("pcr.labyrinth.owner.status_for_3"),
        "opening_slots_invalid" or "opening_identity_required" or "opening_creation_identity_required"=>PcrText.T("pcr.labyrinth.owner.status_for_4"),
        "opening_roster_required"=>PcrText.T("pcr.labyrinth.owner.status_for_5"),
        "opening_selection_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_6"),
        "character_identity_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_7"),
        "character_identity_ambiguous"=>PcrText.T("pcr.labyrinth.owner.status_for_8"),
        "opening_joined_unknown" or "game_port_invitation_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_9"),
        "portrait_joined_unknown" or "portrait_joined_layout_unknown" or "portrait_ambiguous" or "portrait_conflicting"=>PcrText.T("pcr.labyrinth.owner.status_for_10"),
        "character_not_visible"=>PcrText.T("pcr.labyrinth.owner.status_for_11"),
        "character_acquisition_click_limit"=>PcrText.T("pcr.labyrinth.owner.status_for_12"),
        "character_readback_unknown" or "character_count_unknown" or "character_page_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_13"),
        "battle_result_unknown" or "battle_wait_restore_failed"=>PcrText.T("pcr.labyrinth.owner.status_for_14"),
        "team_identity_unknown" or "team_readback_unknown" or "team_selection_changed"=>PcrText.T("pcr.labyrinth.owner.status_for_15"),
        "special_equipment_result_unknown" or "special_equipment_input_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_16"),
        "special_equipment_dialog_unresolved" or "special_equipment_unowned_dialog" or "special_equipment_timeout"
            or "special_equipment_guard_failed" or "special_equipment_readback_unknown" or "special_equipment_already_attempted"
            =>PcrText.T("pcr.labyrinth.owner.status_for_17"),
        "special_equipment_install_failed" or "special_equipment_resources_invalid"=>PcrText.T("pcr.labyrinth.owner.status_for_18"),
        "observation_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_19"),
        "native_input_not_sent"=>PcrText.T("pcr.labyrinth.owner.status_for_20"),
        "shop_blocked" or "shop_readback_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_21"),
        "scene_unhandled" or "scene_unknown"=>PcrText.T("pcr.labyrinth.owner.status_for_22"),
        null or "" or "legacy_idle_confirmed" or "legacy_no_pending"=>SettingsStatusFor(outcome),
        _=>PcrText.T("pcr.labyrinth.owner.status_for_23", SettingsStatusFor(outcome), outcome) };

    // 实时日志面板一行；VM 会再带前缀写一份进共享日志，以便落盘与导出。
    private static void Trace(TaskQueueViewModel vm,string text) => vm.AddLabyrinthLog(text);
    private static string InferenceMode(JObject request) => request.Value<bool>("cpu_only") ? PcrText.T("pcr.labyrinth.owner.inference_mode")
        : request.Value<bool>("webgpu") ? PcrText.T("pcr.labyrinth.owner.inference_mode_3") : PcrText.T("pcr.labyrinth.owner.inference_mode_2");

    private static string MissingResult(string stage,string mode,uint? code)
    {
        var exit=code.HasValue ? $"0x{code.Value:X8}" : "尚不可用";
        return $"黎明界执行组件未返回有效结果。最后阶段：{stage} 推理设置：{mode}，退出码：{exit}。";
    }

    private static string ProgressCount(JObject value,JObject request) {
        if (value["completed"] is not JObject completed || request["settings"]?["goals"] is not JArray goals) return "";
        int total=0,done=0;
        foreach (var goal in goals) {
            var id=(int?)goal["guild_id"]; var target=(int?)goal["clears"];
            if (id is null || target is null || target<1 || target>999) return "";
            var current=completed[id.Value.ToString(CultureInfo.InvariantCulture)];
            if (current?.Type!=JTokenType.Integer || (int)current<0 || (int)current>target) return "";
            total+=target.Value; done+=(int)current;
        }
        return PcrText.T("pcr.labyrinth.owner.progress_count", done, total);
    }
    internal static async Task RequestStartAsync(TaskQueueViewModel vm) {
        Run run;
        JObject request;
        long feedbackRun;
        lock (PcrProfileRunGate.StartGate) {
            if (PcrProfileRunGate.Busy || !vm.CanEditPcrTarget) return;
            feedbackRun=vm.BeginPcrRunFeedback();
            // 从点击开始就记：启动阶段失败也要在面板上有据可查。
            Trace(vm,$"—— 本次开始 {DateTime.Now:MM-dd HH:mm} ——");
            Trace(vm,"已请求开始，正在校验黎明界配置与运行资源…");
            try {
                if (!vm.IsLabyrinthProfile) throw new InvalidOperationException("黎明界配置入口无效。");
                var settings=vm.LabyrinthSettings;
                settings.HideCredentials();
                settings.Save();
                if (vm.CurrentDevice is not AdbDeviceInfo device || !AdbEditorDialogViewModel.TryNormalizePcrAdbTarget(device.AdbPath,device.AdbSerial,out var path,out var serial))
                    throw new InvalidOperationException("请先在设备栏选择有效的 ADB 目标。");
                bool webgpu=Instances.PerformanceUserControlModel.UseWebGpu;
                request=settings.BuildStartRequest(path,serial,webgpu,
                    !webgpu && Instances.PerformanceUserControlModel.GpuOption is { IsDirectML: false, Device: InferenceDevice.CPU },
                    deferCapture:true);
                current=run=new Run(vm) { FastCapture = Instances.PerformanceUserControlModel.UseMuMuCapture };
                settings.IsPaused=false;
                settings.PausePending=false;
                vm.IsRunning=true;
                settings.Progress=PcrText.T("pcr.labyrinth.owner.request_start_async");
                PcrProfileRunGate.Notify();
            } catch (Exception ex) {
                vm.LabyrinthSettings.Status=ex.Message;
                vm.ShowPcrStartError(feedbackRun,PcrText.T("pcr.labyrinth.owner.request_start_async_2", ex.Message));
                vm.FinishPlayerLog("not_started");
                vm.Processor.AddLog(ex.Message,(IBrush?)null);
                return;
            }
        }
        var released=false;
        Trace(vm, (bool?)request["reconcile_legacy"] == true ? "仅登录并核对旧局，不撤退、不开图。"
            : (string?)request["token_source"]=="device" ? "使用模拟器中的登录令牌读取完整地图。"
            : "使用账号密码登录并读取完整地图。");
        var cancelled=false;
        var startupTimedOut=false;
        var finished=false;
        var terminalOutcome="stopped";
        using var timeout=new CancellationTokenSource(TimeSpan.FromHours(24));
        using var startup=new CancellationTokenSource(TimeSpan.FromSeconds(30));
        using var cancel=CancellationTokenSource.CreateLinkedTokenSource(run.Cancel.Token,timeout.Token,startup.Token);
        string? timedStage="validating";
        var stageClock=Stopwatch.StartNew();
        void RecordStartupFailure(string reason) {
            if (StartupLabelSource(timedStage) is not { } label || vm.PlayerLog is not { } log) return;
            vm.ReceivePlayerLog(feedbackRun,new JObject {
                ["run_id"]=log.RunId, ["function"]="labyrinth", ["event"]="diagnostic",
                ["stage"]=timedStage, ["stage_label"]=label, ["reason"]=reason,
                ["wait_ms"]=(long)stageClock.Elapsed.TotalMilliseconds,
                ["budget_ms"]=(long)(StartupWait(timedStage)?.TotalMilliseconds ?? 30_000),
                ["missing_failure"]="启动子阶段没有对应的失败原帧。"
            });
        }
        void TrackStartup(string? stage) {
            if (stage==timedStage) return;
            if (StartupLabelSource(timedStage) is { } previous)
                Trace(vm,$"{previous}耗时 {stageClock.Elapsed.TotalSeconds:F1} 秒。");
            timedStage=StartupLabelSource(stage) is null ? null : stage;
            stageClock.Restart();
        }
        try {
            var root=PcrAlphaOwner.Repository;
            PcrRuntimePaths.RequireUpdateComplete(AppContext.BaseDirectory,root);
            var script=Path.Combine(root,"scripts","start-labyrinth-owned-agent.py");
            if (!File.Exists(script)) throw new InvalidOperationException("黎明界执行组件缺失，请重新解压完整候选包。");
            var arguments = new[] { "-X", "utf8", "-B", "-u", script };
            if (vm.PlayerLog is { } playerLog) arguments = arguments.Concat(new[] { "--player-log", playerLog.RunId }).ToArray();
            async Task<PcrWindowsChild> StartWorkerAsync() {
                cancel.Token.ThrowIfCancellationRequested();
                var child=run.Child=new PcrWindowsChild();
                child.StartWithEnvironment(PcrRuntimePaths.ResolvePython(root),root,
                    PcrMuMuCapture.EnvironmentFor(run.FastCapture),arguments);
                await child.Send(request.ToString(Formatting.None)).WaitAsync(cancel.Token);
                if (request.Value<bool>("cpu_only")) request.Remove("credentials");
                return child;
            }
            if ((string?)request["capture_backend"] == PcrCaptureBackends.EmulatorExtras) {
                Trace(vm,"正在核对所选设备和 MuMu 实例…");
                await Task.Run(() => PcrCaptureScheme.BindLabExtras(request), cancel.Token);
                cancel.Token.ThrowIfCancellationRequested();
            }
            var worker=await StartWorkerAsync();
            var lastLogged=string.Empty;
            var resumeProgress=string.Empty;
            string? lastStage="validating";
            bool CanRetryCpu() => (request.ContainsKey("credentials") || (string?)request["token_source"]=="device") && !request.Value<bool>("cpu_only")
                && !vm.LabyrinthSettings.IsPaused && !vm.LabyrinthSettings.PausePending;
            async Task RetryCpuAsync(string reason) {
                vm.IsLabyrinthDeviceConnected=false;
                await Task.Run(worker.Dispose);
                cancel.Token.ThrowIfCancellationRequested();
                request["cpu_only"]=true;
                request["webgpu"]=false;
                lastStage="validating";
                TrackStartup(lastStage);
                startup.CancelAfter(StartupWait(lastStage)!.Value);
                vm.LabyrinthSettings.Progress=PcrText.T("pcr.labyrinth.owner.retry_cpu_async", reason);
                Trace(vm,vm.LabyrinthSettings.Progress);
                worker=await StartWorkerAsync();
            }
            while (true) {
                cancel.Token.ThrowIfCancellationRequested();
                if (!await worker.Lines.Reader.WaitToReadAsync(cancel.Token)) {
                    // The pipes may close just before Windows signals the process handle.
                    var exitCode=await Task.Run(() => worker.WaitForExitCode(1000));
                    cancel.Token.ThrowIfCancellationRequested();
                    if (exitCode==0xC0000005 && CanRetryCpu()
                        && (lastStage=="ocr_warmup" || (lastStage=="resources" && request.Value<bool>("webgpu")))) {
                        var mode=request.Value<bool>("webgpu") ? "WebGPU" : PcrText.T("pcr.labyrinth.owner.inference_mode_2");
                        await RetryCpuAsync(PcrText.T("pcr.labyrinth.owner.request_start_async_3", mode));
                        continue;
                    }
                    terminalOutcome="worker_no_result";
                    RecordStartupFailure(terminalOutcome);
                    throw new InvalidOperationException(MissingResult(vm.LabyrinthSettings.Progress,InferenceMode(request),exitCode));
                }
                if (!worker.Lines.Reader.TryRead(out var line)) continue;
                if (line.Error) continue; // never display SDK exception text or tokens
                JObject value;
                try {
                    if (line.Text.Length>16384) throw new JsonException();
                    value=JObject.Parse(line.Text,new JsonLoadSettings {
                        DuplicatePropertyNameHandling=DuplicatePropertyNameHandling.Error });
                } catch { throw new InvalidOperationException("黎明界组件返回了无效消息，本次任务已停止。"); }
                var kind=(string?)value["kind"];
                // Background logs and pause notifications can arrive during the human wait.
                if (kind is "progress" or "result") PcrCaptchaHost.Hide();
                if (kind=="player_log") { vm.ReceivePlayerLog(feedbackRun,value); continue; }
                if (kind=="control") {
                    var state=(string?)value["state"];
                    if (value.Properties().Count()!=2 || state is not ("paused" or "running"))
                        throw new InvalidOperationException("黎明界暂停状态无效，本次任务已停止。");
                    if (state=="paused") {
                        stageClock.Stop();
                        resumeProgress=vm.LabyrinthSettings.Progress;
                        vm.LabyrinthSettings.IsPaused=true;
                        vm.LabyrinthSettings.Progress=PcrText.T("pcr.labyrinth.owner.request_start_async_4");
                        startup.CancelAfter(Timeout.InfiniteTimeSpan);
                    } else {
                        stageClock.Start();
                        vm.LabyrinthSettings.IsPaused=false;
                        vm.LabyrinthSettings.Progress=resumeProgress;
                        startup.CancelAfter(StartupWait(lastStage) ?? TimeSpan.FromSeconds(30));
                    }
                    vm.LabyrinthSettings.PausePending=false;
                    Trace(vm,state=="paused" ? "已暂停。" : "继续本次任务。");
                    continue;
                }
                if (kind=="log") {
                    // Live business trace from the owner; display only, no protocol meaning.
                    var text=(string?)value["text"];
                    if (text is { Length: > 0 and <= 512 }) Trace(vm,text);
                    continue;
                }
                if (kind=="captcha") {
                    request.Remove("credentials");
                    if (!PcrLabyrinthCaptchaMessage.TryParse(line.Text,out var captcha))
                        throw new InvalidOperationException("人工验证码消息无效，本次任务已停止。");
                    lock (PcrProfileRunGate.StartGate) {
                        cancel.Token.ThrowIfCancellationRequested();
                        if (!ReferenceEquals(current,run) || !vm.IsRunning || run.Child==null || run.Child.Exited)
                            throw new InvalidOperationException("人工验证码等待已结束，本次任务已停止。");
                    }
                    // Show the same loopback page inside the main window; only when the
                    // embedded window is unavailable fall back to the default browser.
                    var inApp=await PcrCaptchaHost.OpenAsync(captcha!.Url);
                    cancel.Token.ThrowIfCancellationRequested();
                    if (!inApp) {
                        // The overlay keeps the one-use page available through its
                        // player-clicked copy/open buttons; only browsers that fail to
                        // start should not stop the wait.
                        try { captcha.OpenPage(UrlUtilities.OpenUrl); } catch { }
                    }
                    // Retain the 300-second human wait plus the bounded remaining login requests.
                    startup.CancelAfter(TimeSpan.FromSeconds(600));
                    vm.LabyrinthSettings.Progress=inApp
                        ? PcrText.T("pcr.labyrinth.owner.request_start_async_5")
                        : PcrText.T("pcr.labyrinth.owner.request_start_async_6");
                    lastLogged=vm.LabyrinthSettings.Progress;
                    Trace(vm,lastLogged);
                    continue;
                }
                if (kind=="progress") {
                    var stage=(string?)value["stage"];
                    TrackStartup(stage);
                    lastStage=stage;
                    // The worker starts OCR warmup only after the ADB controller is connected and bound.
                    if (stage=="ocr_warmup") vm.IsLabyrinthDeviceConnected=true;
                    // Only a pre-login warmup crash may replay this request.
                    if (StartupLabel(stage) is null)
                        request.Remove("credentials");
                    if (StartupWait(stage) is { } wait) startup.CancelAfter(wait);
                    vm.LabyrinthSettings.Progress=stage switch {
                        "ocr_warmup"=>PcrText.T("pcr.labyrinth.owner.request_start_async_7", InferenceMode(request)),
                        "ocr_ready"=>PcrText.T("pcr.labyrinth.owner.request_start_async_8"),
                        "authenticating"=>PcrText.T("pcr.labyrinth.owner.request_start_async_9"),
                        "recovering"=>PcrText.T("pcr.labyrinth.owner.request_start_async_10"),
                        "retiring"=>PcrText.T("pcr.labyrinth.owner.request_start_async_11"),
                        "retrying"=>PcrText.T("pcr.labyrinth.owner.request_start_async_12"),
                        "ready"=>PcrText.T("pcr.labyrinth.owner.request_start_async_13"),
                        "opening"=>PcrText.T("pcr.labyrinth.owner.request_start_async_15"), "handoff"=>PcrText.T("pcr.labyrinth.owner.request_start_async_14"),
                        "playing"=>PcrText.T("pcr.labyrinth.owner.request_start_async_17"), "cleared"=>PcrText.T("pcr.labyrinth.owner.request_start_async_16"),
                        "moving"=>PcrText.T("pcr.labyrinth.owner.request_start_async_18"), "team"=>PcrText.T("pcr.labyrinth.owner.request_start_async_19"),
                        "battle"=>PcrText.T("pcr.labyrinth.owner.request_start_async_21"), "shop"=>PcrText.T("pcr.labyrinth.owner.request_start_async_20"),
                        "reward"=>PcrText.T("pcr.labyrinth.owner.request_start_async_22"),
                        _ when StartupLabel(stage) is { } label=>PcrText.T("pcr.labyrinth.owner.request_start_async_23", label),
                        _=>PcrText.T("pcr.labyrinth.owner.request_start_async_24") };
                    vm.LabyrinthSettings.Progress+=ProgressCount(value,request);
                    // One line per visible change keeps the panel readable.
                    if (vm.LabyrinthSettings.Progress!=lastLogged) {
                        lastLogged=vm.LabyrinthSettings.Progress;
                        Trace(vm,lastLogged);
                    }
                }
                if (kind=="result") {
                    if ((string?)value["outcome"]=="complete" && (bool?)value["batch_complete"]!=true)
                        throw new InvalidOperationException("黎明界通关结果不完整，本次未确认完成。");
                    var outcome=(string?)value["outcome"];
                    if (outcome=="runtime_ocr_preparation_failed" && request.Value<bool>("webgpu") && CanRetryCpu()
                        && lastStage is ("resources" or "ocr_warmup")) {
                        await RetryCpuAsync(PcrText.T("pcr.labyrinth.owner.request_start_async_25"));
                        continue;
                    }
                    terminalOutcome=outcome ?? "unknown";
                    finished=!string.IsNullOrWhiteSpace(outcome) && outcome!="stopped";
                    vm.LabyrinthSettings.Progress=outcome switch {
                        "complete"=>PcrText.T("pcr.labyrinth.owner.request_start_async_26"),
                        "legacy_idle_confirmed" or "legacy_no_pending"=>PcrText.T("pcr.labyrinth.owner.request_start_async_27"),
                        _=>PcrText.T("pcr.labyrinth.owner.request_start_async_28") };
                    var smartHint=(string?)request["settings"]?["route"]?["mode"]=="smart_score"
                        ? SmartStopHint(outcome) : null;
                    vm.LabyrinthSettings.Status=smartHint ?? SettingsStatusFor(outcome);
                    // 固定运行栏与日志复用同一原因；设置卡片保持原内容。
                    lastLogged=vm.LabyrinthSettings.Progress+ProgressCount(value,request);
                    vm.LabyrinthSettings.Progress=lastLogged;
                    Trace(vm,lastLogged);
                    var reason=smartHint is null ? StatusFor(outcome) : PcrText.T("pcr.labyrinth.owner.status_for_23", smartHint, outcome);
                    if (outcome is "complete" or "legacy_idle_confirmed" or "legacy_no_pending") Trace(vm,reason);
                    else vm.ShowPcrStartError(feedbackRun,reason);
                    break; // Terminal receipt; the owned Job closes descendant pipes in finally.
                }
            }
        } catch (OperationCanceledException) {
            startupTimedOut=startup.IsCancellationRequested && !run.Cancel.IsCancellationRequested;
            if (startupTimedOut) RecordStartupFailure("startup_timeout");
            TrackStartup(null);
            cancelled=true;
            vm.PcrCleanupPending=true;
            var waiting=vm.LabyrinthSettings.Progress.TrimEnd('…');
            vm.LabyrinthSettings.Progress=PcrText.T("pcr.labyrinth.owner.request_start_async_29");
            Trace(vm,vm.LabyrinthSettings.Progress);
            vm.LabyrinthSettings.Status=startupTimedOut ? PcrText.T("pcr.labyrinth.owner.request_start_async_30", waiting) : PcrText.T("pcr.labyrinth.owner.settings_status_for_35");
            if (startupTimedOut) vm.ShowPcrStartError(feedbackRun,vm.LabyrinthSettings.Status);
            else Trace(vm,vm.LabyrinthSettings.Status);
            if (run.Child is { Exited: false }) {
                try {
                    await run.Child.Send("{\"kind\":\"stop\"}").WaitAsync(TimeSpan.FromSeconds(1));
                    // The owned process exiting is the stop boundary: allow the bounded
                    // 90-second native action and 20-second cleanup to finish. Its stdout/
                    // stderr pipes can stay open after exit while a descendant of this
                    // private Job keeps an inherited handle, so pipe EOF is not an exit
                    // signal; Dispose terminates the Job and proves the final exit.
                    var exitedBy=DateTime.UtcNow.AddSeconds(120);
                    while (!run.Child.Exited && DateTime.UtcNow<exitedBy)
                        await Task.Delay(50);
                } catch { /* The private Job enforces final exit below. */ }
            }
        } catch (Exception ex) {
            // Local construction failures contain no credentials. The child's
            // network errors are intentionally never interpolated into UI logs.
            vm.LabyrinthSettings.Status=ex is IOException ? PcrText.T("pcr.labyrinth.owner.request_start_async_31") : ex.Message;
            vm.ShowPcrStartError(feedbackRun,vm.LabyrinthSettings.Status);
        } finally {
            try {
            TrackStartup(null);
            PcrCaptchaHost.Hide();
            vm.IsLabyrinthDeviceConnected=false;
            vm.PcrCleanupPending=true;
            Trace(vm,"任务已结束，正在释放执行资源…");
            request.Remove("credentials");
            try {
                if (run.Child!=null) await Task.Run(run.Child.Dispose);
                released=true;
            } catch {
                vm.LabyrinthSettings.Status=PcrText.T("pcr.labyrinth.owner.request_start_async_32");
                vm.ShowPcrStartError(feedbackRun,vm.LabyrinthSettings.Status);
            }
            if (released) {
                if (cancelled) vm.LabyrinthSettings.Progress=PcrText.T("pcr.labyrinth.owner.request_start_async_28");
                lock (PcrProfileRunGate.StartGate) {
                    if (ReferenceEquals(current,run)) current=null;
                    cancelled|=run.Cancel.IsCancellationRequested;
                    run.Cancel.Dispose();
                    vm.IsRunning=false;
                    vm.LabyrinthSettings.IsPaused=false;
                    vm.LabyrinthSettings.PausePending=false;
                    PcrProfileRunGate.Notify();
                }
            }
            vm.Processor.AddLog(vm.LabyrinthSettings.Status,(IBrush?)null);
            vm.PcrCleanupPending=false;
            vm.FinishPlayerLog(!released ? "cleanup_unconfirmed" : startupTimedOut ? "startup_timeout"
                : cancelled ? "stopped" : terminalOutcome);
            } finally { run.Completion.TrySetResult(); }
        }
        if (released && finished && !cancelled)
            vm.Processor.HandleAfterTaskOperation();
    }
}
