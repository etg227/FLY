using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml.Markup;
using Microsoft.UI.Xaml.XamlTypeInfo;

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
        Report("ComWrappers initialized");
        Application.Start(_ =>
        {
            SynchronizationContext.SetSynchronizationContext(
                new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
            Report("Creating application");
            try { new App(); } catch (Exception e) { Report(e.ToString()); throw; }
        });
    }
}

internal sealed partial class App : Application, IXamlMetadataProvider
{
    readonly XamlControlsXamlMetaDataProvider metadata = new();
    public IXamlType GetXamlType(Type type) => metadata.GetXamlType(type);
    public IXamlType GetXamlType(string name) => metadata.GetXamlType(name);
    public XmlnsDefinition[] GetXmlnsDefinitions() => metadata.GetXmlnsDefinitions();
    private Window? window;
    public App()
    {
        UnhandledException += (_, e) => Program.Report(e.Exception.ToString());
        Program.Report("Loading resources");
        Resources.MergedDictionaries.Add(new XamlControlsResources());
    }
    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        Program.Report("Creating window");
        window = new Window { Content = new Button { Content = "FLY" } };
        window.Activate();
        Program.Report("Activated");
        if (Program.Smoke) Verify();
    }

    private async void Verify()
    {
        await Task.Delay(400);
        Program.Report("OK");
        window!.Close();
    }
}
