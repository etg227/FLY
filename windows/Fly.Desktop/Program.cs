using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Fly.Desktop;

internal static class Program
{
    internal static bool Smoke { get; private set; }
    internal static void Report(string line)
    {
        if (Smoke) File.AppendAllText(Path.Combine(AppContext.BaseDirectory, "smoke.txt"), line + "\n");
    }

    [STAThread]
    static void Main(string[] args)
    {
        Smoke = args.Contains("--smoke");
        AppDomain.CurrentDomain.UnhandledException += (_, e) => Report(e.ExceptionObject.ToString()!);
        Report("Starting WinUI");
        WinRT.ComWrappersSupport.InitializeComWrappers();
        Application.Start(_ =>
        {
            SynchronizationContext.SetSynchronizationContext(
                new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
            new App();
        });
    }
}

internal sealed partial class App : Application
{
    private Window? window;
    public App()
    {
        UnhandledException += (_, e) => Program.Report(e.Exception.ToString());
        Resources.MergedDictionaries.Add(new XamlControlsResources());
    }
    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        window = new Window { Content = new Button { Content = "FLY" } };
        window.Activate();
        if (Program.Smoke) Verify();
    }

    private async void Verify()
    {
        await Task.Delay(400);
        Program.Report("OK");
        window!.Close();
    }
}
