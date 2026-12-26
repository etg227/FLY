using Fly.Core;
using System.Reflection;

var ran = 0;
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
