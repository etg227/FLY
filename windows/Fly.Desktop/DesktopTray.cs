using System.Runtime.InteropServices;
using Microsoft.UI.Dispatching;

namespace Fly.Desktop;

/// <summary>Notification area and second-launch activation, compatible with the v0.11 launcher.</summary>
internal sealed class DesktopTray : IDisposable
{
    private const string Title = "FLY.TrayWindow";
    private const string ShowMessage = "FLY.ShowMainWindow";
    private static Mutex? instance;

    // Called before Application.Start, and released on the same thread after it returns.
    internal static bool TryAcquire()
    {
        var mutex = new Mutex(false, @"Local\FLY-etg227-main");
        bool acquired;
        try { acquired = mutex.WaitOne(0); }
        catch (AbandonedMutexException) { acquired = true; }
        if (acquired)
        {
            instance = mutex;
            return true;
        }
        mutex.Dispose();
        nint existing = FindWindowW(null, Title);
        uint message = RegisterWindowMessageW(ShowMessage);
        if (existing != 0 && message != 0) PostMessageW(existing, message, 0, 0);
        return false;
    }

    internal static void Release()
    {
        if (instance is null) return;
        instance.ReleaseMutex();
        instance.Dispose();
        instance = null;
    }

    private const uint Callback = 0x8001, NonClientDestroy = 0x0082;
    private const int LeftUp = 0x0202, RightUp = 0x0205, ContextMenu = 0x007B;
    private const int Select = 0x400, KeyboardSelect = 0x401;
    private const uint Add = 0, Modify = 1, Delete = 2, SetVersion = 4;
    private readonly uint showMessage = RegisterWindowMessageW(ShowMessage);
    private readonly uint taskbarCreated = RegisterWindowMessageW("TaskbarCreated");
    private readonly DispatcherQueue queue = DispatcherQueue.GetForCurrentThread();
    private readonly Action show, quit;
    private readonly SubclassProc proc;
    private NotifyData data;
    private bool version4;
    internal bool Available { get; private set; }

    internal DesktopTray(nint hwnd, Action show, Action quit)
    {
        this.show = show;
        this.quit = quit;
        proc = HandleMessage;
        // A hidden, owned top-level window can receive Explorer broadcasts. Keep its
        // old title so even the previous launcher can reactivate the new UI.
        const uint toolWindow = 0x80, popup = 0x80000000;
        nint receiver = CreateWindowExW(toolWindow, "STATIC", Title, popup, 0, 0, 0, 0, hwnd, 0, 0, 0);
        if (receiver == 0) return;
        if (!SetWindowSubclass(receiver, proc, 1, 0))
        {
            DestroyWindow(receiver);
            return;
        }
        const uint imageIcon = 1, fromFile = 0x10;
        data = new NotifyData
        {
            Size = (uint)Marshal.SizeOf<NotifyData>(),
            Window = receiver,
            Id = 1,
            Flags = 1 | 2 | 4 | 0x80, // message, icon, tooltip, show standard tip in version 4
            CallbackMessage = Callback,
            Icon = LoadImageW(0, Path.Combine(AppContext.BaseDirectory, "Assets", "FLY.ico"),
                imageIcon, GetSystemMetrics(49), GetSystemMetrics(50), fromFile),
            Tip = "FLY",
            Version = 4
        };
        AddIcon();
    }

    private void AddIcon()
    {
        Available = data.Icon != 0 && (Shell_NotifyIconW(Add, ref data) || Shell_NotifyIconW(Modify, ref data));
        version4 = Available && Shell_NotifyIconW(SetVersion, ref data);
    }

    private void Dispatch(Action action) => queue.TryEnqueue(() =>
    {
        if (data.Window != 0) action();
    });

    private nint HandleMessage(nint hwnd, uint message, nuint w, nint l, nuint id, nuint reference)
    {
        if (message == NonClientDestroy)
        {
            RemoveWindowSubclass(hwnd, proc, id);
            if (Available) Shell_NotifyIconW(Delete, ref data);
            if (data.Icon != 0) DestroyIcon(data.Icon);
            data = default;
            Available = false;
        }
        else if (message != 0 && message == showMessage)
        {
            Dispatch(show);
            return 0;
        }
        else if (message != 0 && message == taskbarCreated)
        {
            AddIcon();
            if (!Available) Dispatch(show); // don't strand a hidden window after Explorer restarts
            return 0;
        }
        else if (message == Callback)
        {
            int notification = (int)(l & 0xFFFF);
            if (version4 ? notification is Select or KeyboardSelect : notification == LeftUp)
                Dispatch(show);
            else if (version4 ? notification == ContextMenu : notification == RightUp)
                ShowMenu(hwnd, w);
            return 0;
        }
        return DefSubclassProc(hwnd, message, w, l);
    }

    private void ShowMenu(nint hwnd, nuint coordinates)
    {
        nint menu = CreatePopupMenu();
        if (menu == 0) return;
        try
        {
            AppendMenuW(menu, 0, 1, "打开 FLY");
            AppendMenuW(menu, 0x800, 0, null);
            AppendMenuW(menu, 0, 2, "退出 FLY");
            SetMenuDefaultItem(menu, 1, false);
            var pt = new Point { X = (short)coordinates, Y = (short)(coordinates >> 16) };
            if (!version4 || (pt.X == -1 && pt.Y == -1)) GetCursorPos(out pt);
            SetForegroundWindow(hwnd);
            const uint rightButton = 2, noNotify = 0x80, returnCommand = 0x100;
            int item = TrackPopupMenu(menu, returnCommand | rightButton | noNotify, pt.X, pt.Y, 0, hwnd, 0);
            PostMessageW(hwnd, 0, 0, 0);
            if (item == 1) Dispatch(show);
            if (item == 2) Dispatch(quit);
        }
        finally { DestroyMenu(menu); }
    }

    public void Dispose()
    {
        // WM_NCDESTROY also handles owner shutdown if the window was closed first.
        if (data.Window != 0) DestroyWindow(data.Window);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Point { public int X, Y; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NotifyData
    {
        public uint Size;
        public nint Window;
        public uint Id, Flags, CallbackMessage;
        public nint Icon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Tip;
        public uint State, StateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string? Info;
        public uint Version;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string? InfoTitle;
        public uint InfoFlags;
        public Guid Guid;
        public nint BalloonIcon;
    }

    private delegate nint SubclassProc(nint hwnd, uint msg, nuint w, nint l, nuint id, nuint reference);
    [DllImport("comctl32.dll")] private static extern bool SetWindowSubclass(nint hwnd, SubclassProc proc, nuint id, nuint data);
    [DllImport("comctl32.dll")] private static extern bool RemoveWindowSubclass(nint hwnd, SubclassProc proc, nuint id);
    [DllImport("comctl32.dll")] private static extern nint DefSubclassProc(nint hwnd, uint msg, nuint w, nint l);
    [DllImport("shell32.dll", ExactSpelling = true)] private static extern bool Shell_NotifyIconW(uint operation, ref NotifyData data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern nint CreateWindowExW(uint exStyle, string type, string title, uint style,
        int x, int y, int width, int height, nint owner, nint menu, nint instance, nint param);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern nint FindWindowW(string? type, string title);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern uint RegisterWindowMessageW(string name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern nint LoadImageW(nint instance, string path, uint type, int cx, int cy, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern bool AppendMenuW(nint menu, uint flags, nuint id, string? label);
    [DllImport("user32.dll")] private static extern bool PostMessageW(nint hwnd, uint msg, nuint w, nint l);
    [DllImport("user32.dll")] private static extern bool DestroyWindow(nint hwnd);
    [DllImport("user32.dll")] private static extern bool DestroyIcon(nint icon);
    [DllImport("user32.dll")] private static extern int GetSystemMetrics(int index);
    [DllImport("user32.dll")] private static extern nint CreatePopupMenu();
    [DllImport("user32.dll")] private static extern bool DestroyMenu(nint menu);
    [DllImport("user32.dll")] private static extern bool SetMenuDefaultItem(nint menu, uint item, bool byIndex);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out Point pt);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(nint hwnd);
    [DllImport("user32.dll")] private static extern int TrackPopupMenu(nint menu, uint flags, int x, int y, int reserved, nint hwnd, nint rect);
}
