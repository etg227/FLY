using Microsoft.UI.Dispatching;
using System.Runtime.InteropServices;

namespace Fly.Desktop;

internal static class Program
{
    internal static string Variant = "";
    internal static bool Smoke { get; private set; }
    internal static void Report(string line)
    {
        if (Smoke) File.AppendAllText(Path.Combine(AppContext.BaseDirectory, "smoke.txt"), line + "\n");
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(nint parent, string text, string title, uint flags);

    internal static void Failure(Exception e)
    {
        if (Smoke) { Report(e.ToString()); return; }
        var message = e switch {
            InvalidDataException => "设置或规则文件损坏。请保留 private 备份，并用全新目录打开。",
            UnauthorizedAccessException or IOException => "请将完整压缩包解压到可写目录后再启动。",
            _ => $"界面初始化失败（{e.HResult:X8}）。请确认所有运行库和资源都已完整解压。"
        };
        MessageBoxW(0, message, "FLY", 16);
    }

    [STAThread]
    static void Main(string[] args)
    {
        Smoke = args.Contains("--smoke");
        if (Smoke)
        {
            Variant = args.Length > 1 ? args[1] : "";
            AppDomain.CurrentDomain.UnhandledException += (_, e) => Report("Unhandled: " + e.ExceptionObject);
            AppDomain.CurrentDomain.FirstChanceException += (_, e) => Report("First chance: " + e.Exception);
        }
        if (!Smoke && !DesktopTray.TryAcquire()) return;
        try
        {
            Report("Starting WinUI");
            WinRT.ComWrappersSupport.InitializeComWrappers();
            Application.Start(_ =>
            {
                SynchronizationContext.SetSynchronizationContext(
                    new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
                try { new App(); } catch (Exception e) { Failure(e); throw; }
            });
        }
        finally { DesktopTray.Release(); }
    }
}

public partial class App : Application
{
    private MainWindow? window;
    public App()
    {
        UnhandledException += (_, e) => {
            Program.Report("XAML error: " + e.Message);
            if (e.Exception is { } ex) Program.Failure(ex);
        };
        Program.Report("Loading resources");
#if !TYPECHECK
        InitializeComponent();
#endif
    }

    protected override async void OnLaunched(LaunchActivatedEventArgs args)
    {
        var path = Program.Smoke ? Directory.CreateTempSubdirectory("fly-ui-").FullName : AppContext.BaseDirectory;
        try
        {
            Program.Report("Creating window");
            window = new MainWindow(path);
            window.Activate();
            Program.Report("Activated");
            if (!Program.Smoke) return;
            if (Program.Variant != "")
            {
                await Task.Delay(1100);
                Program.Report("Isolated render " + Program.Variant);
                window.FinishSmoke();
                return;
            }
            await window.VerifyAsync();
            Directory.Delete(path, true);
            Program.Report("OK");
            window.FinishSmoke();
        }
        catch (Exception error)
        {
            Program.Failure(error);
            Environment.ExitCode = 1;
            Exit();
        }
    }
}
