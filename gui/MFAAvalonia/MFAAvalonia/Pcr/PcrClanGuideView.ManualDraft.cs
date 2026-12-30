using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Threading;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public static partial class PcrClanDailyPlan
{
    // Reopen exactly the row used by the matcher. A saved draft for a different
    // account must never replace the original row or lend it a confirmation.
    internal static PcrClanGuideDocument ManualDraft(PcrClanGuideDocument selected, PcrClanManualTeam team,
        string guidePath, string? expectedHash, PcrClanGuide.PlanInputs inputs)
    {
        var source = team.Source;
        if (team.Boss is not int boss || boss is < 1 or > 5 || (team.AllowedBossMask & (1 << (boss - 1))) == 0)
            throw new InvalidDataException("请为这支队伍选择可用的 BOSS。");
        var saved = PcrClanGuide.Read(guidePath, out var stamp);
        if (expectedHash != stamp || inputs.Stamp(source.BundlePath) != source.BundleSha256)
            throw new IOException("原作业已经更新，请重新载入后配队。");
        var value = new PcrClanGuideDocument
        {
            SnapshotPath = selected.SnapshotPath, SnapshotSha256 = selected.SnapshotSha256
        };
        if (team.FromSavedJob)
        {
            if (!saved.SavedJobs.TryGetValue(team.Key, out var reviewed) || string.IsNullOrEmpty(reviewed.ConfirmedFor)
                || !string.IsNullOrEmpty(source.ConfirmedFor) && reviewed.ConfirmedFor != source.ConfirmedFor
                || !string.Equals(reviewed.SnapshotPath, selected.SnapshotPath, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("已核对的作业或账号发生变化，请重新配队。");
            value.SavedJobs.Add(team.Key, reviewed);
        }
        PcrClanGuide.Select(value, source.BundlePath, source.JobId, inputs);
        value.SavedJobs = saved.SavedJobs;
        value.ConfirmedFor = null;
        var job = value.Job;
        if (Material(PcrClanGuide.Material(job)) != source.MaterialSha256 ||
            inputs.Stamp(team.ImagePath) != team.ImageSha256 || (string?)job["source"]?["image_sha256"] != team.ImageSha256)
            throw new InvalidDataException("作业内容或原图已改变，请重新配队。");
        var capture = job["source"]?["kind"] != null;
        if (capture && team.HasStarMismatch)
            throw new InvalidDataException("截图作业要求的星级与本号不同，请在作业库核对原图及出战星级。");
        if (team.Generic)
        {
            if (capture || job["boss"]?.Type != JTokenType.Null)
                throw new InvalidDataException("当前作业不允许重新指定 BOSS。");
            job["boss"] = boss;
            job["boss_name"] = "";
        }
        else if ((int?)job["boss"] != boss) throw new InvalidDataException("指定目标与原作业不符。");
        if (!capture)
        {
            if ((string?)job["phase"] == "BC" && team.Phase is "B" or "C") job["phase"] = team.Phase;
            job["unit_ids"] = new JArray(team.Roster.Select(m => m.UnitId));
            job["stars"] = new JArray(team.Roster.Select(m => m.Stars));
            var sets = new JObject();
            foreach (var member in team.Roster)
                sets[member.UnitId.ToString(System.Globalization.CultureInfo.InvariantCulture)] =
                    member.Set is "开" or "关" ? new JValue(member.Set == "开") : JValue.CreateNull();
            job["set_by_unit"] = sets;
            // ApplyDisplay normally offers unconfirmed member proposals as a fallback.
            // The matcher already resolved those by identity, including conflicts.
            job.Remove("members");
        }
        job["support_mode"] = "none";
        job["support_unit_id"] = JValue.CreateNull();
        return value;
    }
}

public sealed partial class PcrClanGuideView
{
    internal async Task LoadManualDraftAsync(PcrClanGuideDocument selected, PcrClanManualTeam team, Func<bool> isCurrent)
    {
        if (!isCurrent()) return;
        if (loading || !loaded || !executionLoaded)
            throw new InvalidOperationException("请先重新载入作业库与执行模式。");
        var version = ++loadVersion;
        var hash = loadedHash;
        var showImages = sourceDetails.IsExpanded;
        SetLoading(true);
        try
        {
            using var data = await Task.Run(() =>
            {
                var inputs = new PcrClanGuide.PlanInputs();
                var draft = PcrClanDailyPlan.ManualDraft(selected, team, statePath, hash, inputs);
                var display = PrepareDisplay(draft, showImages, inputs);
                if (display.Snapshot != null && PcrClanGuide.Stamp(statePath) == hash) return display;
                display.Dispose();
                throw new InvalidDataException("账号资料或作业已变化，请重新读取后配队。");
            }).ConfigureAwait(false);
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (version != loadVersion || !isCurrent()) return;
                var current = CaptureRecommendationContext();
                if (current.SnapshotPath != selected.SnapshotPath || current.SnapshotSha256 != selected.SnapshotSha256)
                    throw new IOException("已切换账号，请重新配队。");
                bundle = data.Bundle;
                cacheNotice.Text = "";
                ApplyDisplay(data);
                SynchronizeSelection();
                simulationDraft = execution.Mode == PcrClanDailyExecution.FormalDaily;
                workspaceTabs.SelectedIndex = 0;
                UpdateWorkspace(openPage: true);
                status.Text = PcrText.T("pcr.clan.guide.view.manual.draft.load_manual_draft_async")
                    + (team.HasStarMismatch ? PcrText.T("pcr.clan.guide.view.manual.draft.load_manual_draft_async_2") : "");
                ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
            });
        }
        finally
        {
            await Dispatcher.UIThread.InvokeAsync(() => { if (version == loadVersion) SetLoading(false); });
        }
    }
}
