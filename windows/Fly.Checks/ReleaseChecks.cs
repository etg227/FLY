using Fly.Core;
using System.Text.Json;

public static class ReleaseChecks
{
    public static async Task RunAsync()
    {
        static string? Check(string tag, string installed = Releases.Version, bool draft = false, bool preview = false)
        {
            var payload = JsonSerializer.SerializeToElement(new { tag_name = tag, draft, prerelease = preview });
            return Releases.NewerStableTag(payload, installed);
        }

        if (Check("v0.12.0") != "v0.12.0" || Check("v0.12.0", "0.12.0") != null ||
            Check("v0.12.1", "0.12.0") != "v0.12.1" || Check("v1.0.0") != "v1.0.0" ||
            Check("v0.12.1", draft: true) != null || Check("v0.12.1", preview: true) != null)
            throw new Exception("Stable release comparison failed");

        foreach (string tag in new[] { "v0.11.99", "v0.12.1-rc.1", "v01.2.3", "v1.2.3.4", "v1.2", "1.2.3",
                     "v1.2.3/path", "v1.2.3 ", "v1.2.3?next", "v99999999999.0.0" })
            if (Check(tag) != null) throw new Exception("Accepted an invalid or outdated release tag");

        using var cancelled = new CancellationTokenSource();
        cancelled.Cancel();
        try { await Releases.NewerAsync(cancelled.Token); }
        catch (OperationCanceledException) { return; }
        throw new Exception("Update check ignored cancellation");
    }
}
