using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;

namespace Fly.Core;

public static class EngineChecks
{
    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    private static async Task ExpectRefusalAsync(Func<Task> run)
    {
        try { await run(); }
        catch (InvalidOperationException) { return; }
        throw new InvalidOperationException("Unsafe operation was accepted");
    }

    private static void CheckOwner()
    {
        var table = new byte[4 + 24 * 2];
        BinaryPrimitives.WriteInt32LittleEndian(table, 2);
        var row = table.AsSpan(4 + 24);
        BinaryPrimitives.WriteUInt32BigEndian(row[4..], 0x7F000001);
        BinaryPrimitives.WriteUInt16BigEndian(row[8..], 19090);
        BinaryPrimitives.WriteInt32LittleEndian(row[20..], 3456);
        Check(WinProcess.OwnsListener(table, 19090, 3456), "Missed loopback listener");
        Check(!WinProcess.OwnsListener(table, 19090, 3457), "Accepted foreign listener");
        Check(!WinProcess.OwnsListener(table, 19091, 3456), "Accepted wrong port");
        Check(!WinProcess.OwnsListener(table[..^1], 19090, 3456), "Accepted truncated listener table");
        row[4] = 0;
        Check(!WinProcess.OwnsListener(table, 19090, 3456), "Accepted non-loopback listener");
    }

    private static async Task CheckArchiveAsync(string dir)
    {
        var archive = Path.Combine(dir, "broken.zip");
        var exe = Path.Combine(dir, "mihomo.exe");
        await File.WriteAllBytesAsync(archive, [80, 75, 3, 4]);
        await ExpectRefusalAsync(() => CoreHost.ExtractVerifiedAsync(archive, exe, default));
        Check(!File.Exists(exe), "Wrote executable from unknown archive");

        var sample = Environment.GetEnvironmentVariable("FLY_TEST_CORE_ZIP");
        if (string.IsNullOrEmpty(sample))
        {
            sample = Path.Combine(AppContext.BaseDirectory, "core", "mihomo-verified.zip");
            if (!File.Exists(sample)) return;
        }
        using var image = await CoreHost.ExtractVerifiedAsync(sample, exe, default);
        Check(image.Length == 61241856 && image.CanRead && !image.CanWrite, "Unexpected image or access");
        if (OperatingSystem.IsWindows())
        {
            // Validate a minimal offline profile as the current user. Never launch TUN from tests.
            using var folder = WinProcess.LockDirectory(dir);
            using var host = new CoreHost(_ => { });
            await host.WriteConfigAsync(dir, "mode: rule\nrules:\n  - MATCH,DIRECT\n", default);
            var yaml = Directory.GetFiles(dir, "session-*.yaml").Single();
            await WinProcess.ValidateAsync(exe, dir, yaml, default);
        }
        Console.WriteLine("Pinned Mihomo ZIP and binary validated");
    }

    public static async Task RunAsync()
    {
        CheckOwner();
        var dir = Directory.CreateTempSubdirectory("fly host 测试 ").FullName;
        try
        {
            var log = new List<string>();
            var engine = new Engine(log.Add);
            await ExpectRefusalAsync(() => engine.SwitchAsync(default));
            var request = new SessionRequest(dir, [], new Options(19090, 1000, "", [], new(), false, [], [], false, []));
            await engine.RunAsync(request, _ => throw new Exception(), _ => throw new Exception(), new(true));
            Check(log.Count == 0 && !Directory.EnumerateFileSystemEntries(dir).Any(), "Cancelled startup made changes");

            using (var occupied = new TcpListener(IPAddress.Loopback, 0))
            {
                occupied.Start();
                int port = ((IPEndPoint)occupied.LocalEndpoint).Port;
                await ExpectRefusalAsync(() => { CoreHost.CheckPort(port); return Task.CompletedTask; });
                occupied.Stop();
                CoreHost.CheckPort(port);
            }

            const string secret = "sensitive-test-value";
            using (var host = new CoreHost(log.Add))
            {
                await host.WriteConfigAsync(dir, secret, default);
                var yaml = Directory.GetFiles(dir, "session-*.yaml").Single();
                Check(await File.ReadAllTextAsync(yaml) == secret, "Configuration mismatch");
                host.DeleteConfig();
                Check(!File.Exists(yaml), "Config survived readiness");
                await host.WriteConfigAsync(dir, secret, default);
            }
            Check(!Directory.EnumerateFiles(dir).Any(), "Config survived shutdown");
            Check(log.All(x => !x.Contains(secret)), "Configuration logged");
            await CheckArchiveAsync(dir);
        }
        finally { Directory.Delete(dir, recursive: true); }
    }
}
