using Fly.Core;
using System.Reflection;

var ran = 0;
var pinned = Environment.GetEnvironmentVariable("FLY_TEST_CORE_ZIP");
var original = Environment.GetEnvironmentVariable("FLY_TEST_MIHOMO");
DirectoryInfo? home = null;
FileStream? image = null;
try
{
    // On Windows run the same loopback-only provider and controller tests
    // against the exact Windows executable included in the distribution.
    if (OperatingSystem.IsWindows() && !string.IsNullOrEmpty(pinned))
    {
        home = Directory.CreateTempSubdirectory("fly-offline-");
        var path = Path.Combine(home.FullName, "mihomo.exe");
        image = await CoreHost.ExtractVerifiedAsync(pinned, path, default);
        Environment.SetEnvironmentVariable("FLY_TEST_MIHOMO", path);
    }
    foreach (var check in Assembly.GetExecutingAssembly().GetTypes()
        .Where(t => t.Name.EndsWith("Checks", StringComparison.Ordinal))
        .OrderBy(t => t.Name))
    {
        var method = check.GetMethod("RunAsync", BindingFlags.Public | BindingFlags.Static);
        if (method == null) continue;
        await (Task)method.Invoke(null, null)!;
        Console.WriteLine($"{check.Name} passed");
        ran++;
    }
    if (ran == 0) throw new InvalidOperationException("No checks found");
}
finally
{
    image?.Dispose();
    Environment.SetEnvironmentVariable("FLY_TEST_MIHOMO", original);
    home?.Delete(true);
}
