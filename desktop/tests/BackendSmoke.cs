using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using AIStudyAssistant;

internal static class BackendSmoke
{
    public static void Main(string[] args)
    {
        // Require a unique, test-owned settings directory.
        string root = Path.Combine(Path.GetFullPath(args[2]), Guid.NewGuid().ToString("N"));
        Environment.SetEnvironmentVariable("AISTUDY_DATA_DIR", root);
        const string key = "GEMINI_API_KEY";
        const string sample = "sample-test-key";
        BackendClient.SaveKey(key, sample);
        string path = Path.Combine(root, "settings", key + ".dpapi");
        if (File.ReadAllText(path).Contains(sample)) throw new Exception("Unprotected provider key");
        string previous = null;
        for (int i = 0; i < 2; i++)
        {
            using (var client = BackendClient.StartAsync(args[0], args[1]).GetAwaiter().GetResult())
            {
                var http = client.Http;
                using (var guest = new HttpClient(new HttpClientHandler { UseProxy = false }))
                using (var denied = guest.GetAsync(new Uri(http.BaseAddress, "projects")).Result)
                    if (denied.StatusCode != HttpStatusCode.Unauthorized) throw new Exception("Authentication");
                string token = http.DefaultRequestHeaders.Authorization.Parameter;
                if (String.IsNullOrEmpty(token) || previous == token) throw new Exception("Session reuse");
                previous = token;
                if (i == 0)
                {
                    var body = new StringContent("{\"name\":\"Course\"}", Encoding.UTF8, "application/json");
                    using (var response = http.PostAsync("projects", body).Result)
                        response.EnsureSuccessStatusCode();
                }
                if (!http.GetStringAsync("projects").Result.Contains("Course"))
                    throw new Exception("Project did not survive restart");
            }
            BackendClient.SaveKey(key, "");
        }
        if (File.Exists(path)) throw new Exception("Key removal failed");
        Console.WriteLine("Desktop startup, authentication, DPAPI, shutdown and restart passed");
    }
}
