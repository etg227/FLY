using System.Net;
using System.Text.Json;

namespace Fly.Core;

/// <summary>Check stable versions on demand. Never follow release data to an asset or execute code.</summary>
public static class Releases
{
    internal const string Version = "0.12.0-preview.2";
    private const string Latest = "https://api.github.com/repos/etg227/FLY/releases/latest";
    private static readonly HttpClient Client = new(new SocketsHttpHandler
    {
        AllowAutoRedirect = false,
        UseCookies = false,
        PooledConnectionLifetime = TimeSpan.FromMinutes(5)
    })
    {
        Timeout = TimeSpan.FromSeconds(8),
        MaxResponseContentBufferSize = 2 * 1024 * 1024
    };

    public static async Task<string?> NewerAsync(CancellationToken token)
    {
        try
        {
            token.ThrowIfCancellationRequested();
            using var request = new HttpRequestMessage(HttpMethod.Get, Latest);
            request.Headers.UserAgent.ParseAdd($"FLY-Windows/{Version}");
            request.Headers.Accept.ParseAdd("application/vnd.github+json");
            using var response = await Client.SendAsync(request, token).ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.NotFound) return null;
            response.EnsureSuccessStatusCode();
            var data = await response.Content.ReadAsByteArrayAsync(token).ConfigureAwait(false);
            using var release = JsonDocument.Parse(data);
            return NewerStableTag(release.RootElement, Version);
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or JsonException or OperationCanceledException)
        {
            token.ThrowIfCancellationRequested();
            throw new InvalidOperationException("暂时无法从 GitHub 检查更新，请稍后重试。");
        }
    }

    internal static string? NewerStableTag(JsonElement release, string current)
    {
        if (release.ValueKind != JsonValueKind.Object ||
            !release.TryGetProperty("draft", out var draft) || draft.ValueKind != JsonValueKind.False ||
            !release.TryGetProperty("prerelease", out var preview) || preview.ValueKind != JsonValueKind.False ||
            !release.TryGetProperty("tag_name", out var tag) || tag.ValueKind != JsonValueKind.String ||
            tag.GetString() is not { Length: >= 6 and <= 33 } text || text[0] != 'v' ||
            !System.Version.TryParse(text.AsSpan(1), out var target) ||
            target.Build < 0 || target.Revision != -1 || text != $"v{target}") return null;

        var parts = current.Split('-', 2);
        var installed = System.Version.Parse(parts[0]);
        // v0.12.0 final supersedes every 0.12.0 preview, but not an installed 0.12.0 final.
        return target > installed || (target == installed && parts.Length == 2) ? text : null;
    }
}
