using Fly.Core;

static class DashboardChecks
{
    public static async Task RunAsync()
    {
        var dir = Directory.CreateTempSubdirectory("fly-dashboard-").FullName;
        try
        {
            Dashboard Open() => new(dir, Path.Combine(AppContext.BaseDirectory, "rules"), action => action());
            var state = Open();
            if (state.Selected.Length != state.Rules.Length || state.Selected.Length < 12) throw new Exception("Initial selection");
            state.Select([]);
            if (Open().Selected.Length != 0) throw new Exception("Empty selection lost");
            try { state.Start(); throw new Exception("Started with empty selection"); }
            catch (InvalidOperationException) { }
            state.Add("https://www.example.org/page?token=hidden", "Example");
            var single = Open().Selected.Single();
            if (!single.Custom || single.Domains.Single() != "example.org") throw new Exception("New website");
            state.Remove(single.Id);
            state.Select(["spotify"]);
            var copy = Open();
            if (copy.Selected.Single().Id != "spotify" || copy.Pending) throw new Exception("Persistence");
            for (int i = 0; i < 300; i++) copy.Log($"message {i}");
            if (copy.LogText.Split(Environment.NewLine).Length != 200) throw new Exception("Log bound");
            await copy.StopAsync();
        }
        finally { Directory.Delete(dir, true); }
    }
}
