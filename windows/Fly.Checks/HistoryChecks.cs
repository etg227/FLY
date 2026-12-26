using System.Text.Json;

namespace Fly.Core;

public static class HistoryChecks
{
    private sealed class Clock : TimeProvider
    {
        public DateTimeOffset Now = new(2026, 5, 31, 23, 59, 58, TimeSpan.Zero);
        public override DateTimeOffset GetUtcNow() => Now;
        public override TimeZoneInfo LocalTimeZone => TimeZoneInfo.Utc;
        public override long TimestampFrequency => TimeSpan.TicksPerSecond;
        public override long GetTimestamp() => Now.Ticks;
    }

    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    public static async Task RunAsync()
    {
        var root = Directory.CreateTempSubdirectory("FlyHistory-");
        try
        {
            var clock = new Clock();
            var dir = root.CreateSubdirectory("runtime");
            var path = Path.Combine(dir.FullName, "usage.json");
            File.WriteAllText(path, """
                {"days":{
                    "2026-02-01":{"proxied":1},
                    "2026-05-01":{"proxied":-1,"direct":"12"},
                    "2026-05-31":{"proxied":5,"direct":7,"unknown":"ignored"},
                    "not-a-date":{"proxied":99}
                }}
                """);
            var history = new UsageHistory(root.FullName, clock);
            var week = history.LastWeek();
            Check(week.Length == 7 && week[0].Day == new DateOnly(2026, 5, 25) &&
                week[6] == (new DateOnly(2026, 5, 31), 5L, 7L), "Week order and totals");
            Check(history.Totals(false) == (5, 7) && history.Totals(true) == (5, 19), "Read v0.11 day/month");
            void Add(long p, long d) => history.Sample(new Traffic(999, 808, p, d, true));
            history.BeginSession();
            Add(20, 4);
            Add(20, 4);
            Add(-1, 8);
            Add(25, 1);
            Check(history.Totals(false) == (30, 16), "Repeated, invalid and independently reset counters");
            history.BeginSession();
            Add(30, 12);
            Check(history.Totals(true) == (60, 40), "BeginSession resets counters, not history");
            clock.Now = clock.Now.AddSeconds(3);
            Add(32, 15);
            Check(history.Totals(true) == (2, 3) && history.Totals(false) == (2, 3), "Local month rollover");
            clock.Now = clock.Now.AddDays(1);
            Add(40, 15); // Triggers a background checkpoint.
            Add(41, 19);
            history.Flush();
            var reloaded = new UsageHistory(root.FullName, clock);
            Check(reloaded.Totals(false) == (9, 4) && reloaded.Totals(true) == (11, 7), "Checkpoint race or lost data");
            using var json = JsonDocument.Parse(File.ReadAllText(path));
            var days = json.RootElement.GetProperty("days");
            Check(days.EnumerateObject().Count() == 4 && !days.TryGetProperty("2026-02-01", out _) &&
                days.EnumerateObject().All(p => p.Value.EnumerateObject().All(x => x.Name is "proxied" or "direct")),
                "Retention and data minimization");
            File.WriteAllText(path, "{broken");
            var recovered = new UsageHistory(root.FullName, clock);
            Check(recovered.Totals(true) == (0, 0), "Damaged history");
            recovered.Sample(new Traffic(0, 0, 5, 12, false));
            File.Delete(path);
            Directory.CreateDirectory(path); // A write failure must remain retryable.
            recovered.Flush();
            Directory.Delete(path);
            await Task.Run(recovered.Flush);
            Check(new UsageHistory(root.FullName, clock).Totals(false) == (5, 12), "Retry after failed flush");
        }
        finally { root.Delete(true); }
    }
}
