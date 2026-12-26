using System.Globalization;
using System.Text.Json;

namespace Fly.Core;

/// <summary>Stores only local calendar dates and byte counts in the v0.11 usage file.</summary>
public sealed class UsageHistory
{
    private readonly record struct Bytes(long Proxied, long Direct)
    {
        private static long Add(long x, long y) => x + Math.Min(y, long.MaxValue - x);
        public static Bytes operator +(Bytes a, Bytes b) =>
            new(Add(a.Proxied, b.Proxied), Add(a.Direct, b.Direct));
    }

    private const int KeepDays = 62;
    private readonly TimeProvider clock;
    private readonly string path;
    private readonly Dictionary<DateOnly, Bytes> days = new();
    private readonly object stateLock = new();
    private readonly object fileLock = new();
    private long previousProxy, previousDirect, lastSave;
    private bool dirty;
    private Task saving = Task.CompletedTask;
    private DateOnly Today => DateOnly.FromDateTime(clock.GetLocalNow().DateTime);

    public UsageHistory(string dataRoot) : this(dataRoot, TimeProvider.System) { }

    internal UsageHistory(string dataRoot, TimeProvider clock)
    {
        this.clock = clock;
        path = Path.Combine(dataRoot, "runtime", "usage.json");
        lastSave = clock.GetTimestamp();
        Load();
    }

    private void Load()
    {
        static long Counter(JsonElement row, string name) =>
            row.TryGetProperty(name, out var value) &&
            long.TryParse(value.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var n) && n > 0 ? n : 0;
        try
        {
            if (!File.Exists(path)) return;
            using var json = JsonDocument.Parse(File.ReadAllText(path));
            if (json.RootElement.ValueKind != JsonValueKind.Object ||
                !json.RootElement.TryGetProperty("days", out var table) || table.ValueKind != JsonValueKind.Object) return;
            var cutoff = Today.AddDays(-KeepDays);
            foreach (var item in table.EnumerateObject())
            {
                if (item.Value.ValueKind != JsonValueKind.Object ||
                    !DateOnly.TryParseExact(item.Name, "yyyy-MM-dd", CultureInfo.InvariantCulture,
                        DateTimeStyles.None, out var day) || day < cutoff) continue;
                days[day] = new(Counter(item.Value, "proxied"), Counter(item.Value, "direct"));
            }
        }
        catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException)
        {
            // Missing or unreadable statistics must not prevent a connection.
        }
    }

    public void BeginSession()
    {
        lock (stateLock) previousProxy = previousDirect = 0;
    }

    private static long Delta(long current, ref long previous)
    {
        if (current < 0) return 0;
        long delta = current >= previous ? current - previous : current;
        previous = current;
        return delta;
    }

    public void Sample(Traffic traffic)
    {
        lock (stateLock)
        {
            var delta = new Bytes(Delta(traffic.ProxiedBytes, ref previousProxy),
                Delta(traffic.DirectBytes, ref previousDirect));
            if (delta != default)
            {
                var day = Today;
                days[day] = days.GetValueOrDefault(day) + delta;
                dirty = true;
            }
            if (dirty && saving.IsCompleted && clock.GetElapsedTime(lastSave) >= TimeSpan.FromSeconds(30))
            {
                lastSave = clock.GetTimestamp();
                saving = Task.Run(Flush);
            }
        }
    }

    public (DateOnly Day, long Proxied, long Direct)[] LastWeek()
    {
        lock (stateLock)
        {
            var today = Today;
            return Enumerable.Range(-6, 7).Select(offset => {
                var date = today.AddDays(offset);
                var bytes = days.GetValueOrDefault(date);
                return (date, bytes.Proxied, bytes.Direct);
            }).ToArray();
        }
    }

    public (long Proxied, long Direct) Totals(bool month)
    {
        lock (stateLock)
        {
            var today = Today;
            var total = days.GetValueOrDefault(today);
            if (month)
                foreach (var (date, bytes) in days)
                    if (date != today && date.Year == today.Year && date.Month == today.Month) total += bytes;
            return (total.Proxied, total.Direct);
        }
    }

    // A final flush may overlap the background checkpoint. Serialize writers but
    // never hold the sampling lock during disk I/O or block the UI on a sample.
    public void Flush()
    {
        lock (fileLock)
        {
            SortedDictionary<DateOnly, Bytes> snapshot;
            lock (stateLock)
            {
                if (!dirty) return;
                var cutoff = Today.AddDays(-KeepDays);
                foreach (var key in days.Keys.Where(d => d < cutoff).ToArray()) days.Remove(key);
                snapshot = new(days);
                dirty = false;
            }

            string tmp = $"{path}.{Guid.NewGuid():N}.tmp";
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                try
                {
                    using (var output = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        JsonSerializer.Serialize(output, new { days = snapshot }, JsonSerializerOptions.Web);
                        output.Flush(true);
                    }
                    File.Move(tmp, path, overwrite: true);
                }
                finally { File.Delete(tmp); }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                lock (stateLock) dirty = true;
            }
        }
    }
}
