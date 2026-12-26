using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;
using Windows.Storage;
using System.Runtime.InteropServices.WindowsRuntime;

namespace Fly.Desktop;

internal sealed partial class MainWindow
{
    internal void FinishSmoke() => Quit();

    // Exercise the real visual tree on a disposable profile. No VPN, external
    // URLs, changes to system settings, or screenshots of the desktop.
    internal async Task VerifyAsync()
    {
        if (!Program.Smoke) throw new InvalidOperationException();
        // Decode is asynchronous on a cold, self-contained Windows installation.
        await WaitForAsync(() => root.ActualWidth >= 340 && action.ActualWidth >= 300 &&
            plane.Source is BitmapImage { PixelWidth: > 0 }, "Window or raster decode");
        await Task.Delay(250);
        Program.Report("Checking home geometry");
        if (root.ActualWidth < 340 || action.ActualWidth < 300 ||
            plane.Source is not BitmapImage { PixelWidth: > 0 })
            throw new InvalidOperationException($"Home layout or paper plane failed: {root.ActualWidth}, {action.ActualWidth}");
        await Capture("Home");
        Motion.Pulse(dot, true);
        Motion.Press(action, true);
        await Task.Delay(60);
        Motion.Press(action, false);
        Motion.Pulse(dot, false);
        find.Text = "Spotify";
        await WaitForAsync(() => screen == Screen.Rules && matches.Length == 1, "Search");
        await Task.Delay(300);
        if (screen != Screen.Rules || matches.Length != 1 || matches[0].Id != "spotify")
            throw new InvalidOperationException("Search did not show Spotify");
        SelectVisible(false);
        if (model.Selected.Any(rule => rule.Id == "spotify")) throw new InvalidOperationException("Rule toggle failed");
        SelectVisible(true);
        find.Text = "";
        await Task.Delay(280);
        await Capture("Rules");
        foreach (var next in new[]{Screen.Home, Screen.Settings, Screen.Home, Screen.Usage, Screen.Logs, Screen.Home})
        {
            Program.Report("Opening " + next);
            Go(next);
            await Task.Delay(320);
            await WaitForAsync(() => deck.Children.Count == 1 && page?.ActualHeight >= 150, "Page " + next);
            if (screen != next || page == null || page.ActualHeight < 150 || deck.Children.Count != 1)
                throw new InvalidOperationException("Unexpected page geometry or a detached layer");
            if (next == Screen.Settings || next == Screen.Usage) await Capture(next.ToString());
            Program.Report("Opened " + next);
        }
        Resize(true);
        await Task.Delay(340);
        await Capture("Wide");
        for (int i = 0; i < 3; i++)
        {
            Go(Screen.Rules);
            await Task.Delay(55);
            Go(Screen.Home);
            await Task.Delay(45);
        }
        await Task.Delay(450);
        if (deck.Children.Count != 1 || page != home || !home.IsHitTestVisible)
            throw new InvalidOperationException("Interrupted transition leaked a visual");
        Program.Report("Rapid navigation, resizing and restoration passed");
    }

    static async Task WaitForAsync(Func<bool> ready, string stage)
    {
        for (int attempt = 0; attempt < 100; attempt++)
        {
            if (ready()) return;
            await Task.Delay(80);
        }
        throw new TimeoutException(stage);
    }

    async Task Capture(string name)
    {
        var bitmap = new RenderTargetBitmap();
        await bitmap.RenderAsync(root);
        if (bitmap.PixelWidth < 300 || bitmap.PixelHeight < 250) throw new InvalidOperationException("No rendered pixels");
        var pixels = (await bitmap.GetPixelsAsync()).ToArray();
        if (!pixels.Where((_, i) => i % 4 == 0).Any(b => b < 160)) throw new InvalidOperationException("Empty render");
        Program.Report($"{name} rendered {bitmap.PixelWidth} x {bitmap.PixelHeight}");
        var dir = await StorageFolder.GetFolderFromPathAsync(dataRoot);
        var file = await dir.CreateFileAsync(name + ".png");
        using (var stream = await file.OpenAsync(FileAccessMode.ReadWrite))
        {
            var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, stream);
            encoder.SetPixelData(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied, (uint)bitmap.PixelWidth,
                (uint)bitmap.PixelHeight, 96, 96, pixels);
            await encoder.FlushAsync();
        }
        var destination = Path.Combine(AppContext.BaseDirectory, "screens");
        Directory.CreateDirectory(destination);
        File.Copy(file.Path, Path.Combine(destination, name + ".png"), true);
    }
}
