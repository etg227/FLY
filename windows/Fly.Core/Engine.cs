using System.ComponentModel;
using System.Security.Cryptography;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("Fly.Checks")]

namespace Fly.Core;

/// <summary>Runs one selective TUN session. Notifications arrive on worker threads.</summary>
public sealed class Engine(Action<string> log)
{
    private sealed record Active(Controller Controller, CancellationToken Token);
    private readonly SemaphoreSlim manual = new(1, 1);
    private Active? active;
    private int running;

    // Including the blocking Windows UAC call, keep all startup and teardown off the UI thread.
    public Task RunAsync(SessionRequest request, Action<NodeResult?> node, Action<Traffic> traffic,
        CancellationToken token) => Task.Run(async () =>
    {
        if (token.IsCancellationRequested) return;
        if (Interlocked.Exchange(ref running, 1) != 0)
            throw new InvalidOperationException("已有加速会话，请先停止。");
        try
        {
            await RunSessionAsync(request, node, traffic, token);
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        catch (InvalidOperationException) { throw; }
        catch (InvalidDataException error) { throw new InvalidOperationException(error.Message); }
        catch (ArgumentException error) { throw new InvalidOperationException(error.Message); }
        catch (Exception error)
        {
            // Do not forward exception details from the filesystem, HTTP stack or shell to logs.
            throw new InvalidOperationException(error switch
            {
                UnauthorizedAccessException => "无法读写内核运行目录，请检查文件权限。",
                IOException => "无法读写内核或节点文件，请检查剩余空间和文件占用。",
                Win32Exception e => $"Windows 无法启动内核（系统错误 {e.NativeErrorCode}）。",
                _ => "加速会话异常，请检查节点来源和内核配置。"
            });
        }
        finally { Volatile.Write(ref running, 0); }
    });

    public async Task<NodeResult> SwitchAsync(CancellationToken token)
    {
        var session = Volatile.Read(ref active) ?? throw new InvalidOperationException("请先启动加速。");
        await manual.WaitAsync(token).ConfigureAwait(false);
        try
        {
            if (!ReferenceEquals(session, Volatile.Read(ref active)))
                throw new InvalidOperationException("加速会话已结束。");
            using var linked = CancellationTokenSource.CreateLinkedTokenSource(token, session.Token);
            return await session.Controller.SwitchAsync(linked.Token).ConfigureAwait(false);
        }
        finally { manual.Release(); }
    }

    private async Task RunSessionAsync(SessionRequest request, Action<NodeResult?> node, Action<Traffic> traffic,
        CancellationToken token)
    {
        var secret = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
        using var host = new CoreHost(log);
        await host.StartAsync(request, secret, token);
        using var controller = new Controller(request, secret, log);
        using var life = CancellationTokenSource.CreateLinkedTokenSource(token);
        var exit = ObserveExitAsync(host, life);
        Task watch = Task.CompletedTask, meter = Task.CompletedTask;
        try
        {
            await controller.WaitReadyAsync(life.Token);
            host.DeleteConfig();
            log("已确认 TUN 和 DNS 配置，正在选择日本节点。");
            var first = await controller.SelectAsync(life.Token);
            life.Token.ThrowIfCancellationRequested();
            Volatile.Write(ref active, new Active(controller, life.Token));
            node(first);
            watch = controller.WatchAsync(node, life.Token);
            meter = SampleAsync(controller, traffic, life.Token);
            await await Task.WhenAny(watch, meter, exit);
            life.Token.ThrowIfCancellationRequested();
            throw new InvalidOperationException("加速监控意外停止。");
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new InvalidOperationException("Mihomo 意外退出，已停止加速。");
        }
        finally
        {
            Volatile.Write(ref active, null);
            life.Cancel();
            try { await Task.WhenAll(exit, watch, meter); }
            catch { /* Keep the original result; shutdown also cancels outstanding requests. */ }
            // Let an in-flight manual change leave the controller before disposing the client.
            await manual.WaitAsync();
            manual.Release();
        }
    }

    private static async Task ObserveExitAsync(CoreHost host, CancellationTokenSource life)
    {
        try
        {
            while (!host.Exited) await Task.Delay(400, life.Token);
        }
        finally { life.Cancel(); }
    }

    private async Task SampleAsync(Controller controller, Action<Traffic> traffic, CancellationToken token)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(1));
        bool warned = false;
        while (await timer.WaitForNextTickAsync(token))
        {
            Traffic sample;
            try { sample = await controller.ReadTrafficAsync(token); }
            catch (InvalidOperationException)
            {
                if (!warned) log("暂时无法读取流量，稍后将自动重试。");
                warned = true;
                continue;
            }
            warned = false;
            traffic(sample);
        }
    }
}
