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
        var stableHeight = deck.ActualHeight;
        Message("测试提示");
        root.UpdateLayout();
        if (Math.Abs(stableHeight - deck.ActualHeight) > 0.1)
            throw new InvalidOperationException("Notification moved the navigation surface");
        notice.Visibility = Visibility.Collapsed;
        root.UpdateLayout();
        Program.Report("Notification left the page layout unchanged");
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
            CheckMotion();
            await Task.Delay(35);
            CheckMotion();
            await Task.Delay(225);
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
            CheckMotion();
            if (!ReferenceEquals(page, rulesView) || matches.Length != model.Rules.Length)
                throw new InvalidOperationException("Cached rules did not restore after search");
            await Task.Delay(36);
            CheckMotion();
            Go(Screen.Home);
            CheckMotion();
            await Task.Delay(26);
            CheckMotion();
        }
        await Task.Delay(220);
        CheckMotion();
        Program.Report($"Horizontal navigation and interruptions passed: {Motion.Travel} DIP, {Motion.EnterMs}/{Motion.ExitMs} ms");
        if (deck.Children.Count != 1 || page != home || !home.IsHitTestVisible)
            throw new InvalidOperationException("Interrupted transition leaked a visual");
        Program.Report("Rapid navigation, resizing and restoration passed");
        await StressNavigationAsync();
    }

    async Task StressNavigationAsync()
    {
        if (model.Active || !model.Selected.Any(rule => rule.Id == "google"))
            throw new InvalidOperationException("Unexpected startup session or missing default Google rule");

        var original = model.Selected.Select(r => r.Id).ToArray();
        Screen[] sequence = [Screen.Rules, Screen.Home, Screen.Settings, Screen.Usage, Screen.Logs, Screen.Home];
        for (var round = 0; round < 20; round++)
        {
            foreach (var next in sequence)
            {
                Go(next);
                CheckMotion();
                if (next == Screen.Rules)
                {
                    find.Text = "Google";
                    await WaitForAsync(() => matches.Any(r => r.Id == "google") && matches.Length < model.Rules.Length,
                        "Search Google");
                    find.Text = "Spotify";
                    await WaitForAsync(() => matches.Length == 1 && matches[0].Id == "spotify", "Restore Spotify");
                }
                await Task.Delay(16 + round % 4);
                CheckMotion();
                if (model.Active || screen != next)
                    throw new InvalidOperationException("Navigation changed session or lost destination");
            }
        }
        await WaitForAsync(() => deck.Children.Count == 1 && page == home, "Stress teardown");
        CheckMotion();
        if (find.Text.Length != 0 || !original.SequenceEqual(model.Selected.Select(r => r.Id)))
            throw new InvalidOperationException("Navigation changed the search or selected rules");
        Program.Report("120 page changes and 40 search updates passed, no session started");
    }

    void CheckMotion()
    {
        if (deck.Children.Count is < 1 or > 2 || page == null || !page.IsHitTestVisible)
            throw new InvalidOperationException("Unexpected layer count or inactive destination");
        foreach (var item in deck.Children)
        {
            var v = item.Translation;
            if (v.Y != 0 || v.Z != 0 || Math.Abs(v.X) > Motion.Travel + .01f || item.IsHitTestVisible != (item == page))
                throw new InvalidOperationException("Navigation moved off the horizontal axis or kept an old input target");
        }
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
