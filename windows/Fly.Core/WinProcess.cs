using Microsoft.Win32.SafeHandles;
using System.Buffers.Binary;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;

namespace Fly.Core;

/// <summary>Only the original process handle and this run's unnamed job are used for stopping.</summary>
internal sealed class WinProcess : IDisposable
{
    private readonly Process child;
    private readonly SafeFileHandle job;
    private SafeProcessHandle? fallback;
    internal bool HasJob => fallback == null;
    private SafeProcessHandle StopHandle => fallback ?? child.SafeHandle;
    private bool disposed;

    private const int JobObjectExtendedLimitInformation = 9;
    private const uint KillOnJobClose = 0x2000;

    [StructLayout(LayoutKind.Sequential)]
    private struct BasicLimits
    {
        public long ProcessTime, JobTime;
        public uint Flags;
        public nuint MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcesses;
        public nuint Affinity;
        public uint Priority, Scheduling;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedLimits
    {
        public BasicLimits Basic;
        public ulong ReadOperations, WriteOperations, OtherOperations, ReadTransfer, WriteTransfer, OtherTransfer;
        public nuint ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern SafeFileHandle CreateJobObjectW(nint security, nint name);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref ExtendedLimits data, int size);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, SafeProcessHandle process);
    [DllImport("kernel32.dll")]
    private static extern nint GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool DuplicateHandle(nint source, SafeProcessHandle handle, nint destination,
        out SafeProcessHandle copy, uint access, bool inherit, uint options);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(SafeProcessHandle handle, uint ms);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(SafeProcessHandle handle, uint code);
    [DllImport("iphlpapi.dll", ExactSpelling = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern uint GetExtendedTcpTable([Out] byte[] table, ref int size, bool order,
        uint family, int tableClass, uint reserved);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern SafeFileHandle CreateFileW(string path, uint access, FileShare share,
        nint security, FileMode mode, uint flags, nint template);

    internal static SafeFileHandle LockDirectory(string path)
    {
        // Metadata-only opens do not participate in Windows sharing checks. Request
        // traverse too, allow child I/O and withhold FILE_SHARE_DELETE through UAC.
        const uint traverse = 0x20, readAttributes = 0x80, backupSemantics = 0x02000000, openReparsePoint = 0x00200000;
        var handle = CreateFileW(path, traverse | readAttributes, FileShare.ReadWrite, 0, FileMode.Open,
            backupSemantics | openReparsePoint, 0);
        try
        {
            if (handle.IsInvalid || (File.GetAttributes(handle) & (FileAttributes.ReparsePoint | FileAttributes.Directory))
                    != FileAttributes.Directory)
                throw new InvalidOperationException("无法锁定内核运行目录，请使用本地普通文件夹。");
            return handle;
        }
        catch
        {
            handle.Dispose();
            throw;
        }
    }

    private WinProcess(Process child, SafeFileHandle job)
    {
        this.child = child;
        this.job = job;
    }

    internal static WinProcess Start(string executable, string home, string config, bool validate)
    {
        var info = new ProcessStartInfo(executable)
        {
            WorkingDirectory = Path.GetDirectoryName(executable)!,
            WindowStyle = ProcessWindowStyle.Hidden,
            UseShellExecute = !validate,
            CreateNoWindow = validate,
            RedirectStandardOutput = validate,
            RedirectStandardError = validate
        };
        if (validate) info.ArgumentList.Add("-t");
        else info.Verb = "runas";
        info.ArgumentList.Add("-d");
        info.ArgumentList.Add(home);
        info.ArgumentList.Add("-f");
        info.ArgumentList.Add(config);

        var job = CreateJobObjectW(0, 0);
        try
        {
            var limits = new ExtendedLimits { Basic = new BasicLimits { Flags = KillOnJobClose } };
            if (job.IsInvalid || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                    ref limits, Marshal.SizeOf<ExtendedLimits>()))
                throw new InvalidOperationException("无法建立 Windows 内核进程保护。");
            // .NET retains the shell's hProcess, including when this is a UAC launch.
            var child = Process.Start(info) ?? throw new InvalidOperationException("启动内核失败，未返回进程句柄。");
            var instance = new WinProcess(child, job);
            try
            {
                if (!AssignProcessToJobObject(job, child.SafeHandle))
                {
                    const int accessDenied = 5;
                    int error = Marshal.GetLastPInvokeError();
                    if (instance.Exited && validate) return instance;
                    if (error != accessDenied)
                        throw new InvalidOperationException($"无法绑定内核进程保护（系统错误 {error}）。");
                    instance.UseHandleFallback();
                }
                return instance;
            }
            catch
            {
                instance.Dispose();
                throw;
            }
        }
        catch (Win32Exception e) when (e.NativeErrorCode == 1223)
        {
            job.Dispose();
            throw new InvalidOperationException("已取消管理员授权。");
        }
        catch
        {
            job.Dispose();
            throw;
        }
    }

    private void UseHandleFallback()
    {
        // Job assignment also requires PROCESS_SET_QUOTA, which can be denied by
        // Windows policy. Require an exact, non-inheritable stop/wait handle to
        // the same kernel object. Never open another process using a PID or name.
        const uint terminate = 1, synchronize = 0x100000;
        var self = GetCurrentProcess();
        if (!DuplicateHandle(self, child.SafeHandle, self, out var copy, terminate | synchronize, false, 0))
            throw new InvalidOperationException("Windows 未授权控制本次内核进程，已取消启动。");
        fallback = copy;
        AppDomain.CurrentDomain.ProcessExit += EmergencyStop;
        AppDomain.CurrentDomain.UnhandledException += EmergencyStop;
    }

    private void EmergencyStop(object? sender, EventArgs args)
    {
        try
        {
            if (fallback is { IsClosed: false } handle) _ = TerminateProcess(handle, 1);
        }
        catch (ObjectDisposedException) { /* Normal shutdown already finished. */ }
    }

    internal static async Task ValidateAsync(string exe, string home, string config, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(15));
        using var validation = Start(exe, home, config, validate: true);
        try
        {
            // Config errors can include provider URLs or tokens. Do not relay subprocess output.
            // Begin*ReadLine drains both anonymous pipes without waiting on a synchronous
            // read if a stalled child has to be terminated at the deadline.
            validation.child.BeginOutputReadLine();
            validation.child.BeginErrorReadLine();
            await validation.child.WaitForExitAsync(deadline.Token);
            if (validation.child.ExitCode != 0)
                throw new InvalidOperationException("Mihomo 配置校验失败，请检查节点来源和分流规则。");
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new InvalidOperationException("Mihomo 配置校验超时。");
        }
    }

    internal bool Exited => WaitForExit(0);

    // Never send the controller bearer token to an unrelated process that bound the port during UAC.
    internal static bool OwnsListener(ReadOnlySpan<byte> table, int port, int pid)
    {
        // MIB_TCPTABLE_OWNER_PID: a DWORD count followed by MIB_TCPROW_OWNER_PID records.
        const int rowLength = 24;
        if (table.Length < 4) return false;
        int count = BinaryPrimitives.ReadInt32LittleEndian(table);
        if (count > (table.Length - 4) / rowLength) return false;
        for (int i = 0; i < count; i++)
        {
            var row = table.Slice(4 + i * rowLength, rowLength);
            if (BinaryPrimitives.ReadUInt32BigEndian(row[4..]) == 0x7F000001 &&
                BinaryPrimitives.ReadUInt16BigEndian(row[8..]) == port &&
                BinaryPrimitives.ReadInt32LittleEndian(row[20..]) == pid)
                return true;
        }
        return false;
    }

    internal async Task WaitForListenerAsync(int port, CancellationToken token)
    {
        const uint ipv4 = 2, insufficientBuffer = 122;
        const int listenersWithPid = 3;
        var table = new byte[8192];
        var timer = Stopwatch.StartNew();
        while (timer.Elapsed < TimeSpan.FromSeconds(25))
        {
            token.ThrowIfCancellationRequested();
            if (Exited) throw new InvalidOperationException("Mihomo 启动后退出，请检查节点配置和 TUN 权限。");
            int size = table.Length;
            uint result = GetExtendedTcpTable(table, ref size, false, ipv4, listenersWithPid, 0);
            if (result == 0)
            {
                if (OwnsListener(table, port, child.Id)) return;
            }
            else if (result == insufficientBuffer && size is > 0 and <= 16 * 1024 * 1024)
                table = new byte[size];
            else throw new InvalidOperationException("无法确认本地控制端口的所属进程。");
            await Task.Delay(125, token);
        }
        throw new InvalidOperationException("等待 Mihomo 控制端口超时，请检查端口冲突或启动权限。");
    }

    private bool WaitForExit(uint milliseconds) => WaitForSingleObject(StopHandle, milliseconds) switch
    {
        0 => true,
        0x102 => false,
        _ => throw new InvalidOperationException("无法确认 Mihomo 进程状态。")
    };

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        job.Dispose();
        try
        {
            // Job termination is asynchronous. Failure of TerminateProcess alone is not a stop failure.
            if (WaitForExit(HasJob ? 400U : 0U)) return;
            _ = TerminateProcess(StopHandle, 1);
            if (!WaitForExit(5000))
                throw new InvalidOperationException("未能确认内核已停止，请检查任务管理器中的 mihomo.exe。");
        }
        finally
        {
            if (fallback != null)
            {
                AppDomain.CurrentDomain.ProcessExit -= EmergencyStop;
                AppDomain.CurrentDomain.UnhandledException -= EmergencyStop;
                fallback.Dispose();
            }
            child.Dispose();
        }
    }
}
