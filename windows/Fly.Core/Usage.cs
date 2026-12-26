using System.Diagnostics;
using System.Text.Json;

namespace Fly.Core;

public sealed partial class Controller
{
    private readonly SemaphoreSlim _traffic = new(1, 1);
    private Dictionary<string, long> _seen = new();
    private long _proxied, _direct, _download, _upload, _sampleTime;
    private bool _spotifyReceived;

    private static long Counter(JsonElement row, string name) =>
        Field(row, name) is { ValueKind: JsonValueKind.Number } field
            && field.TryGetInt64(out long count) && count > 0 ? count : 0;

    private static bool SpotifyClient(JsonElement metadata)
    {
        if (!string.Equals(Text(Field(metadata, "network")), "tcp", StringComparison.OrdinalIgnoreCase)) return false;
        string? process = Text(Field(metadata, "process"));
        if (string.IsNullOrEmpty(process)) process = Text(Field(metadata, "processPath"));
        return string.Equals(Path.GetFileName(process?.Replace('\\', '/')), "Spotify.exe",
            StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>Rates use core totals. Session breakdown uses live connection deltas;
    /// connections that open and close between two samples cannot be classified.</summary>
    public async Task<Traffic> ReadTrafficAsync(CancellationToken token)
    {
        await _traffic.WaitAsync(token).ConfigureAwait(false);
        try
        {
            var data = await RequestAsync("connections", token).ConfigureAwait(false);
            var connections = Field(data, "connections");
            long now = Stopwatch.GetTimestamp();
            double elapsed = _sampleTime == 0 ? 0 : Stopwatch.GetElapsedTime(_sampleTime, now).TotalSeconds;
            long Speed(long current, long previous) =>
                elapsed <= 0 || current < previous ? 0 : (long)((current - previous) / elapsed);
            long download = Counter(data, "downloadTotal"), upload = Counter(data, "uploadTotal");
            long downRate = Speed(download, _download), upRate = Speed(upload, _upload);
            (_sampleTime, _download, _upload) = (now, download, upload);

            Dictionary<string, long> active = new();
            bool checkSpotify = !_spotifyReceived && _request.Rules.Any(rule => rule.Id == "spotify");
            if (connections.ValueKind == JsonValueKind.Array)
            {
                foreach (var row in connections.EnumerateArray())
                {
                    if (Text(Field(row, "id")) is not { Length: > 0 } id) continue;
                    long received = Counter(row, "download");
                    long total = received + Counter(row, "upload");
                    if (!active.TryAdd(id, total)) continue;
                    long previous = _seen.GetValueOrDefault(id);
                    long delta = total < previous ? total : total - previous;
                    var chains = Field(row, "chains");
                    if (chains.ValueKind == JsonValueKind.Array && chains.EnumerateArray().Any(c => Text(c) == Group))
                    {
                        _proxied += delta;
                        if (checkSpotify && received > 0 && SpotifyClient(Field(row, "metadata")))
                            _spotifyReceived = true;
                    }
                    else _direct += delta;
                }
            }
            _seen = active;
            return new Traffic(downRate, upRate, _proxied, _direct, _spotifyReceived);
        }
        finally { _traffic.Release(); }
    }
}
