using Fly.Core;

static class AssetChecks
{
    public static Task RunAsync()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "rules");
        var files = Directory.GetFiles(path, "*.json");
        if (files.Length < 12 || !File.Exists(Path.Combine(path, "spotify.json")))
            throw new InvalidOperationException("Missing rules in publish directory");
        return Task.CompletedTask;
    }
}
