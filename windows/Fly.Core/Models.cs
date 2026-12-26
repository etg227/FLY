namespace Fly.Core;

public sealed record Rule(string Id, string Name, bool IsApp, string[] Processes,
    string[] Domains, string[] ProbeUrls, bool Custom = false);
public sealed record Options(int Port, int TimeoutMs, string ProbeUrl, string[] Keywords,
    Dictionary<string, string> GameExes, bool CloseToTray, string[] SelectedIds,
    string[] KnownIds, bool SubscriptionMode, string[] SubscriptionUrls);
public sealed record SessionRequest(string DataRoot, Rule[] Rules, Options Options);
public sealed record NodeResult(string Name, int DelayMs);
public sealed record Traffic(long DownloadSpeed, long UploadSpeed, long ProxiedBytes,
    long DirectBytes, bool SpotifyReceived);
