using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

internal sealed record PcrClanTrialResult(long Damage, string Kind, string IntentId, long? FullHpLimit);

internal static class PcrClanTrialProof
{
    internal static IReadOnlyDictionary<string, PcrClanTrialResult> Read(string repository,
        IReadOnlyDictionary<string, JObject> plans, int battleSpeed = 2)
        => Read(repository, plans, battleSpeed, CancellationToken.None);

    internal static IReadOnlyDictionary<string, PcrClanTrialResult> Read(string repository,
        IReadOnlyDictionary<string, JObject> plans, int battleSpeed, CancellationToken cancellationToken)
    {
        if (plans.Count == 0) return new Dictionary<string, PcrClanTrialResult>();
        repository = Path.GetFullPath(repository);
        var script = Path.Combine(repository, "scripts", "read-clan-trial-proofs.py");
        if (!File.Exists(script)) throw new FileNotFoundException("缺少公会战实测回执读取程序。", script);
        var start = new ProcessStartInfo(PcrRuntimePaths.ResolvePython(repository))
        {
            WorkingDirectory = repository, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        foreach (var argument in new[] { "-X", "utf8", "-B", script }) start.ArgumentList.Add(argument);
        var request = JsonConvert.SerializeObject(new { plans, battle_speed = battleSpeed });
        var output = RunAsync(start, request, cancellationToken).GetAwaiter().GetResult();
        var reply = JObject.Parse(output, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if (reply["version"]?.Type != JTokenType.Integer || (long)reply["version"]! != 1 || reply["records"] is not JObject rows)
            throw new InvalidDataException("公会战实测回执响应格式错误。");
        var records = new Dictionary<string, PcrClanTrialResult>(StringComparer.Ordinal);
        foreach (var (key, value) in rows)
        {
            if (!plans.ContainsKey(key) || value is not JObject row || row["damage"]?.Type != JTokenType.Integer
                || row["kind"]?.Type != JTokenType.String || (string?)row["kind"] is not ("simulation" or "formal")
                || row["intent_id"]?.Type != JTokenType.String || string.IsNullOrWhiteSpace((string?)row["intent_id"])
                || row["hp_limit"]?.Type is not (JTokenType.Integer or JTokenType.Null))
                throw new InvalidDataException("公会战实测回执条目格式错误。");
            var damage = (long)row["damage"]!;
            var hpLimit = (long?)row["hp_limit"];
            if (damage < 0 || hpLimit <= 0) throw new InvalidDataException("公会战实测回执的伤害或目标血量无效。");
            records.Add(key, new(damage, (string)row["kind"]!, (string)row["intent_id"]!, hpLimit));
        }
        return records;
    }

    private static async Task<string> RunAsync(ProcessStartInfo start, string request, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        using var process = Process.Start(start) ?? throw new InvalidOperationException("无法启动公会战实测回执读取程序。");
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(60));
        var token = timeout.Token;
        var stdout = process.StandardOutput.ReadToEndAsync(token);
        var stderr = process.StandardError.ReadToEndAsync(token);
        try
        {
            await process.StandardInput.WriteAsync(request.AsMemory(), token).ConfigureAwait(false);
            await process.StandardInput.FlushAsync(token).ConfigureAwait(false);
            process.StandardInput.Close();
            await process.WaitForExitAsync(token).ConfigureAwait(false);
            await Task.WhenAll(stdout, stderr).ConfigureAwait(false);
            if (process.ExitCode != 0)
                throw new InvalidDataException($"公会战实测回执读取失败（{process.ExitCode}）。{stderr.Result.Trim()}");
            return stdout.Result;
        }
        catch (OperationCanceledException) when (timeout.IsCancellationRequested && !cancellationToken.IsCancellationRequested)
        {
            throw new TimeoutException("读取公会战实测回执超时。请重试。");
        }
        finally
        {
            if (!process.HasExited)
            {
                try { process.Kill(entireProcessTree: true); }
                catch (InvalidOperationException) when (process.HasExited) { }
                process.WaitForExit(5000);
            }
        }
    }
}
