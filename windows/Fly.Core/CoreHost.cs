using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;

namespace Fly.Core;

/// <summary>Owns the files, locks and child for precisely one TUN session.</summary>
internal sealed class CoreHost(Action<string> log) : IDisposable
{
    // MetaCubeX/mihomo v1.19.35, Windows amd64 v1. Update both pins together with the build.
    private const string ZipSha = "41c6bb95874d4975a4438e7afbebbb148cfc3167bf81d421a7243ceb9a338962";
    private const string ExeSha = "91252a65f22b21fe9185872f38b58e793c994bd2a3749df2327612c827eef292";
    private readonly Stack<IDisposable> locks = new();
    private string? imageDir, config;
    private FileStream? configLock, imageLock;
    private IDisposable? imageDirLock;
    private WinProcess? child;

    internal bool Exited => child is null || child.Exited;

    internal static void CheckPort(int port)
    {
        if (port is < 1024 or > 65535) throw new InvalidOperationException("控制端口必须在 1024 至 65535 之间。");
        try
        {
            using var listener = new TcpListener(IPAddress.Loopback, port) { ExclusiveAddressUse = true };
            listener.Start();
        }
        catch (SocketException)
        {
            throw new InvalidOperationException($"本地控制端口 {port} 不可用，请关闭占用端口的程序或修改设置。");
        }
    }

    private static async Task<FileStream> OpenVerifiedAsync(string path, string sha, CancellationToken token)
    {
        var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
                stream.Length > 64 * 1024 * 1024 ||
                Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, token)) != sha)
                throw new InvalidOperationException("内核文件校验失败，已取消启动。请重新解压完整的 FLY 安装包。");
            stream.Position = 0;
            return stream;
        }
        catch
        {
            stream.Dispose();
            throw;
        }
    }

    internal static async Task<FileStream> ExtractVerifiedAsync(string archive, string exe, CancellationToken token)
    {
        using var source = await OpenVerifiedAsync(archive, ZipSha, token);
        using var zip = new ZipArchive(source, ZipArchiveMode.Read);
        if (zip.Entries.Count != 1 || zip.Entries[0].FullName != "mihomo-windows-amd64-v1.exe")
            throw new InvalidOperationException("内核压缩包内容异常，已取消启动。");
        using (var image = zip.Entries[0].Open())
        using (var destination = new FileStream(exe, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            await image.CopyToAsync(destination, token);
        // Keep this exact image read-locked across validation, UAC and process creation.
        return await OpenVerifiedAsync(exe, ExeSha, token);
    }

    private string PrepareHome(string dataRoot)
    {
        var root = new DirectoryInfo(dataRoot);
        if (root.FullName.StartsWith(@"\\", StringComparison.Ordinal) ||
            new DriveInfo(root.Root.Name).DriveType == DriveType.Network)
            throw new InvalidOperationException("内核需要使用本机文件夹。");
        Stack<DirectoryInfo> parents = new();
        for (var p = root; p.Parent != null; p = p.Parent) parents.Push(p);
        while (parents.TryPop(out var p)) locks.Push(WinProcess.LockDirectory(p.FullName));

        var runtime = Directory.CreateDirectory(Path.Combine(root.FullName, "runtime"));
        locks.Push(WinProcess.LockDirectory(runtime.FullName));
        var home = Directory.CreateDirectory(Path.Combine(runtime.FullName, "winui-mihomo")).FullName;
        locks.Push(WinProcess.LockDirectory(home));
        try
        {
            locks.Push(new FileStream(Path.Combine(home, "session.lock"), FileMode.OpenOrCreate,
                FileAccess.ReadWrite, FileShare.None));
        }
        catch (IOException) { throw new InvalidOperationException("内核运行目录已被占用，请检查其他 FLY 实例。"); }
        // Only our own generated configuration can survive a crash between UAC and API readiness.
        foreach (var file in Directory.EnumerateFiles(home, "session-*.yaml"))
            if (Guid.TryParseExact(Path.GetFileNameWithoutExtension(file)[8..], "N", out _)) File.Delete(file);
        foreach (var dir in Directory.EnumerateDirectories(home, "bin-*"))
        {
            if (!Guid.TryParseExact(Path.GetFileName(dir)[4..], "N", out _)) continue;
            // An abrupt exit can leave this one disposable image. Never recurse
            // into directories, follow junctions or delete other files.
            try
            {
                if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0) continue;
                using (WinProcess.LockDirectory(dir)) File.Delete(Path.Combine(dir, "mihomo.exe"));
                Directory.Delete(dir);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException)
            {
                log("上次运行的临时内核文件仍被占用。");
            }
        }
        var provider = Directory.CreateDirectory(Path.Combine(home, "provider"));
        locks.Push(WinProcess.LockDirectory(provider.FullName));
        return home;
    }

    internal async Task WriteConfigAsync(string home, string yaml, CancellationToken token)
    {
        config = Path.Combine(home, $"session-{Guid.NewGuid():N}.yaml");
        var bytes = Encoding.UTF8.GetBytes(yaml);
        using (var file = new FileStream(config, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            await file.WriteAsync(bytes, token);
        configLock = await OpenVerifiedAsync(config, Convert.ToHexStringLower(SHA256.HashData(bytes)), token);
    }

    internal void DeleteConfig()
    {
        configLock?.Dispose();
        configLock = null;
        if (config == null) return;
        try
        {
            File.Delete(config);
            config = null;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            log("未能清理临时配置，请勿分享 runtime 文件夹。");
        }
    }

    internal async Task StartAsync(SessionRequest request, string secret, CancellationToken token)
    {
        if (!OperatingSystem.IsWindows()) throw new InvalidOperationException("TUN 内核仅支持 Windows。");
        CheckPort(request.Options.Port);
        string home = PrepareHome(request.DataRoot);
        string yaml = await RuleCompiler.BuildAsync(request, home, secret, token);
        string archive = Path.Combine(AppContext.BaseDirectory, "core", "mihomo-verified.zip");
        if (!File.Exists(archive)) throw new InvalidOperationException("缺少随包内核，请重新解压完整的 FLY 安装包。");
        imageDir = Directory.CreateDirectory(Path.Combine(home, $"bin-{Guid.NewGuid():N}")).FullName;
        imageDirLock = WinProcess.LockDirectory(imageDir);
        var exe = Path.Combine(imageDir, "mihomo.exe");
        log("正在校验 Mihomo v1.19.35 和分流配置…");
        imageLock = await ExtractVerifiedAsync(archive, exe, token);
        await WriteConfigAsync(home, yaml, token);
        token.ThrowIfCancellationRequested();
        await WinProcess.ValidateAsync(exe, home, config!, token);
        CheckPort(request.Options.Port);
        token.ThrowIfCancellationRequested();
        log("正在启动 TUN，请确认 Windows 管理员授权。");
        child = WinProcess.Start(exe, home, config!, validate: false);
        if (!child.HasJob)
            log("Windows 限制了进程保护，已改用本次启动的进程句柄。请正常退出 FLY，强制结束 FLY 可能留下内核。");
        await child.WaitForListenerAsync(request.Options.Port, token);
    }

    public void Dispose()
    {
        try { child?.Dispose(); }
        finally
        {
            try
            {
                DeleteConfig();
                imageLock?.Dispose();
                if (imageDir != null && imageDirLock != null)
                {
                    File.Delete(Path.Combine(imageDir, "mihomo.exe"));
                    imageDirLock.Dispose();
                    imageDirLock = null;
                    Directory.Delete(imageDir);
                }
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                log("临时内核文件仍被占用。");
            }
            finally
            {
                imageDirLock?.Dispose();
                while (locks.TryPop(out var handle)) handle.Dispose();
            }
        }
    }
}
