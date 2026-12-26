global using Microsoft.UI.Xaml;
global using Microsoft.UI.Xaml.Controls;
global using Microsoft.UI.Xaml.Media;
global using Microsoft.UI.Xaml.Input;
global using Fly.Core;
global using static Fly.Desktop.Kit;
global using H = Microsoft.UI.Xaml.HorizontalAlignment;
global using V = Microsoft.UI.Xaml.VerticalAlignment;
using System.Numerics;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.UI;
using Windows.UI.ViewManagement;
using Windows.Foundation;

namespace Fly.Desktop;

internal static class Kit
{
    internal const uint Ink = 0x122137, Muted = 0x50647C, Blue = 0x1264BB, Edge = 0xDDE6EF;
    internal static Color ColorOf(uint c, byte opacity = 255) =>
        Color.FromArgb(opacity, (byte)(c >> 16), (byte)(c >> 8), (byte)c);
    internal static SolidColorBrush Paint(uint c, byte opacity = 255) => new(ColorOf(c, opacity));
    internal static LinearGradientBrush Gradient(uint a, uint b) => new()
    {
        StartPoint = new Point(0, 0), EndPoint = new Point(1, 0.6),
        GradientStops = { new() { Color = ColorOf(a) }, new() { Color = ColorOf(b), Offset = 1 } }
    };

    internal static TextBlock Label(string s, double size = 14, uint color = Ink, bool strong = false) => new()
    {
        Text = s, FontSize = size, Foreground = Paint(color),
        FontWeight = strong ? Microsoft.UI.Text.FontWeights.SemiBold : Microsoft.UI.Text.FontWeights.Normal,
        VerticalAlignment = V.Center, TextTrimming = TextTrimming.CharacterEllipsis
    };

    internal static TextBlock Note(string text) => new()
    {
        Text = text, FontSize = 13, Foreground = Paint(Muted), TextWrapping = TextWrapping.Wrap
    };

    internal static FontIcon Glyph(string glyph, double size = 18, uint color = Ink) =>
        new() { Glyph = glyph, FontSize = size, Foreground = Paint(color) };

    internal static Image Picture(string name, double size) => new()
    {
        Source = new BitmapImage(new Uri($"ms-appx:///Assets/{name}.png")),
        Width = size, Height = size, Stretch = Stretch.Uniform
    };

    internal static StackPanel Stack(double gap, params UIElement[] items)
    {
        var p = new StackPanel { Spacing = gap };
        foreach (var item in items) p.Children.Add(item);
        return p;
    }

    internal static StackPanel Row(double gap, params UIElement[] items)
    {
        var p = Stack(gap, items);
        p.Orientation = Orientation.Horizontal;
        p.VerticalAlignment = V.Center;
        return p;
    }

    // Negative sizes use star units. Zero is content-sized.
    internal static Grid Layout(bool rows, params (double size, FrameworkElement item)[] items)
    {
        var grid = new Grid();
        int i = 0;
        foreach (var (size, item) in items)
        {
            var length = size < 0 ? new GridLength(-size, GridUnitType.Star) :
                size == 0 ? GridLength.Auto : new GridLength(size);
            if (rows)
            {
                grid.RowDefinitions.Add(new RowDefinition { Height = length });
                Grid.SetRow(item, i++);
            }
            else
            {
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = length });
                Grid.SetColumn(item, i++);
            }
            grid.Children.Add(item);
        }
        return grid;
    }

    internal static Grid Across(params (double, FrameworkElement)[] items) => Layout(false, items);
    internal static Grid Down(params (double, FrameworkElement)[] items) => Layout(true, items);

    internal static Border Surface(UIElement content, double radius = 20, double inset = 16) => new()
    {
        Child = content, Background = Paint(0xFFFFFF, 232), CornerRadius = new(radius),
        BorderThickness = new(1), BorderBrush = Paint(Edge), Padding = new(inset)
    };

    internal static Button Tap(UIElement content, string hint, Action click, bool filled = false)
    {
        var b = new Button
        {
            Content = content, CornerRadius = new(18), Padding = new(11, 7, 11, 7),
            Background = filled ? Paint(0xE2F0FF) : Paint(0xFFFFFF, 0),
            BorderBrush = Paint(Edge, filled ? (byte)180 : (byte)0),
            HorizontalContentAlignment = H.Center, VerticalContentAlignment = V.Center,
            MinHeight = 36, VerticalAlignment = V.Center
        };
        AutomationProperties.SetName(b, hint);
        ToolTipService.SetToolTip(b, hint);
        b.Click += (_, _) => click();
        b.AddHandler(UIElement.PointerPressedEvent, new PointerEventHandler((_, _) => Motion.Press(b, true)), true);
        b.AddHandler(UIElement.PointerReleasedEvent, new PointerEventHandler((_, _) => Motion.Press(b, false)), true);
        b.PointerCaptureLost += (_, _) => Motion.Press(b, false);
        b.PointerExited += (_, _) => Motion.Press(b, false);
        b.KeyUp += (_, _) => Motion.Press(b, false);
        return b;
    }

    internal static Button Command(string text, Action click) => Tap(Label(text, 14, Blue, true), text, click, true);
    internal static Button Icon(string code, string name, Action click) => Tap(Glyph(code), name, click);
    internal static Visibility Visible(bool show) => show ? Visibility.Visible : Visibility.Collapsed;
    internal static string Bytes(long value)
    {
        string[] units = ["B", "KB", "MB", "GB", "TB", "PB"];
        double n = value;
        int i = 0;
        while (n >= 1024 && i < units.Length - 1) { n /= 1024; i++; }
        return $"{n:0.#} {units[i]}";
    }
}

internal static class Motion
{
    static readonly UISettings Preferences = new();
    internal static bool Enabled => Program.Smoke || Preferences.AnimationsEnabled;

    internal static void Pulse(UIElement item, bool active)
    {
        var compositor = Microsoft.UI.Xaml.Hosting.ElementCompositionPreview.GetElementVisual(item).Compositor;
        var a = compositor.CreateScalarKeyFrameAnimation();
        a.Target = "Opacity";
        if (!active || !Enabled)
        {
            if (Enabled) { Fade(item, 1, 120); return; }
            item.StopAnimation(a);
            item.Opacity = 1;
            return;
        }
        a.Duration = TimeSpan.FromMilliseconds(1240);
        a.IterationBehavior = Microsoft.UI.Composition.AnimationIterationBehavior.Forever;
        a.InsertKeyFrame(0, 1);
        a.InsertKeyFrame(.5f, .28f);
        a.InsertKeyFrame(1, 1);
        item.StartAnimation(a);
    }

    // The compositor takes the current displayed value when a new target
    // interrupts the previous spring. No layout, snapshots or frame timers.
    internal static void Spring(UIElement element, string target, Vector3 value, int period = 285)
    {
        if (!Enabled)
        {
            if (target == "Scale") element.Scale = value;
            else element.Translation = value;
            return;
        }
        var a = Microsoft.UI.Xaml.Hosting.ElementCompositionPreview.GetElementVisual(element).Compositor.CreateSpringVector3Animation();
        a.Target = target;
        a.DampingRatio = .87f;
        a.Period = TimeSpan.FromMilliseconds(period);
        a.FinalValue = value;
        element.StartAnimation(a);
    }

    internal static void Press(FrameworkElement item, bool down)
    {
        item.CenterPoint = new((float)item.ActualWidth / 2, (float)item.ActualHeight / 2, 0);
        Spring(item, "Scale", new Vector3(down ? .963f : 1f, down ? .963f : 1f, 1), down ? 125 : 240);
    }

    internal static void Fade(UIElement item, float opacity, int duration)
    {
        if (!Enabled) { item.Opacity = opacity; return; }
        var a = Microsoft.UI.Xaml.Hosting.ElementCompositionPreview.GetElementVisual(item).Compositor.CreateScalarKeyFrameAnimation();
        a.Target = "Opacity";
        a.Duration = TimeSpan.FromMilliseconds(duration);
        a.InsertKeyFrame(1, opacity);
        item.StartAnimation(a);
    }
}
