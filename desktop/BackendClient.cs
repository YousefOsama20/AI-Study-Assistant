using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace AIStudyAssistant
{
    // Owned by the WPF application for its lifetime. Requires .NET Framework 4.8.
    public sealed class BackendClient : IDisposable
    {
        private static readonly string[] Keys = { "OPENAI_API_KEY", "COHERE_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY" };
        private readonly Process child;
        public HttpClient Http { get; private set; }
        public bool Exited { get { return child.HasExited; } }

        public static string LibraryPath
        {
            get
            {
                string root = Environment.GetEnvironmentVariable("AISTUDY_DATA_DIR");
                return String.IsNullOrWhiteSpace(root)
                    ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                   "AIStudyAssistant")
                    : Path.GetFullPath(root);
            }
        }

        private static string KeyFile(string name)
        {
            if (Array.IndexOf(Keys, name) < 0)
                throw new ArgumentException("Unknown provider key.");
            return Path.Combine(LibraryPath, "settings", name + ".dpapi");
        }

        internal static string ReadRouterKey()
        {
            var file = KeyFile("OPENROUTER_API_KEY");
            if (!File.Exists(file)) return "";
            byte[] bytes = ProtectedData.Unprotect(File.ReadAllBytes(file), null, DataProtectionScope.CurrentUser);
            try { return Encoding.UTF8.GetString(bytes); }
            finally { Array.Clear(bytes, 0, bytes.Length); }
        }

        public static bool HasKey(string name) { return File.Exists(KeyFile(name)); }

        public static string Preference(string name, string fallback)
        {
            string file = Path.Combine(LibraryPath, "settings", name + ".txt");
            return File.Exists(file) ? File.ReadAllText(file).Trim() :
                Environment.GetEnvironmentVariable(name) ?? fallback;
        }

        public static void Remember(string name, string value)
        {
            string dir = Path.Combine(LibraryPath, "settings");
            Directory.CreateDirectory(dir);
            string path = Path.Combine(dir, name + ".txt");
            File.WriteAllText(path + ".tmp", value.Trim());
            if (File.Exists(path)) File.Replace(path + ".tmp", path, null);
            else File.Move(path + ".tmp", path);
        }

        public static string Language
        {
            get
            {
                string path = Path.Combine(LibraryPath, "settings", "ocr-language.txt");
                string value = File.Exists(path) ? File.ReadAllText(path).Trim() : "";
                return value == "en" || value == "ar" ? value : "en+ar";
            }
            set
            {
                if (value != "en" && value != "ar" && value != "en+ar")
                    throw new ArgumentException("Unsupported language.");
                string folder = Path.Combine(LibraryPath, "settings");
                Directory.CreateDirectory(folder);
                File.WriteAllText(Path.Combine(folder, "ocr-language.txt"), value);
            }
        }

        // Save a key from Settings. Pass an empty value to remove it.
        public static void SaveKey(string name, string value)
        {
            string path = KeyFile(name);
            if (String.IsNullOrWhiteSpace(value))
            {
                if (File.Exists(path)) File.Delete(path);
                return;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            byte[] bytes = Encoding.UTF8.GetBytes(value.Trim());
            string temp = path + "." + Guid.NewGuid().ToString("N");
            try
            {
                File.WriteAllBytes(temp, ProtectedData.Protect(bytes, null, DataProtectionScope.CurrentUser));
                if (File.Exists(path)) File.Replace(temp, path, null);
                else File.Move(temp, path);
            }
            finally
            {
                Array.Clear(bytes, 0, bytes.Length);
                if (File.Exists(temp)) File.Delete(temp);
            }
        }

        private BackendClient(Process process) { child = process; }

        // For development, supply the Agent interpreter and src\desktop.py.
        // For a packaged backend, supply its executable alone.
        public static async Task<BackendClient> StartAsync(string executable, string script = null)
        {
            var info = new ProcessStartInfo(Path.GetFullPath(executable))
            {
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true,
                Arguments = script == null ? "" : "\"" + Path.GetFullPath(script) + "\""
            };
            info.EnvironmentVariables["AISTUDY_DATA_DIR"] = LibraryPath;
            info.EnvironmentVariables["AISTUDY_PROFILE"] = "desktop";
            info.EnvironmentVariables["OCR_DEFAULT_LANGUAGE"] = Language;
            foreach (string name in new[] { "GENERATION_BACKEND", "GENERATION_MODEL_ID", "EMBEDDING_BACKEND", "EMBEDDING_MODEL_ID", "EMBEDDING_MODEL_SIZE" })
            {
                string value = Preference(name, "");
                if (value.Length > 0) info.EnvironmentVariables[name] = value;
            }
            foreach (string key in Keys)
            {
                info.EnvironmentVariables.Remove(key);
                string path = KeyFile(key);
                if (!File.Exists(path)) continue;
                byte[] bytes = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
                try { info.EnvironmentVariables[key] = Encoding.UTF8.GetString(bytes); }
                finally { Array.Clear(bytes, 0, bytes.Length); }
            }
            var client = new BackendClient(Process.Start(info));
            foreach (string key in Keys) info.EnvironmentVariables.Remove(key);
            try
            {
                Task<string> line = client.child.StandardOutput.ReadLineAsync();
                if (await Task.WhenAny(line, Task.Delay(90000)).ConfigureAwait(false) != line)
                    throw new TimeoutException("The backend did not start within 90 seconds.");
                string json = await line.ConfigureAwait(false);
                if (String.IsNullOrWhiteSpace(json))
                    throw new IOException("Backend startup failed. Check logs\\backend.log.");
                var ready = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
                var handler = new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false };
                client.Http = new HttpClient(handler)
                {
                    BaseAddress = new Uri("http://127.0.0.1:" + (int)ready["port"] + "/api/v1/")
                };
                client.Http.DefaultRequestHeaders.Authorization =
                    new AuthenticationHeaderValue("Bearer", (string)ready["token"]);
                using (var response = await client.Http.GetAsync("ready").ConfigureAwait(false))
                    response.EnsureSuccessStatusCode();
                return client;
            }
            catch
            {
                client.Dispose();
                throw;
            }
        }

        public void Dispose()
        {
            if (Http != null) Http.Dispose();
            try
            {
                if (!child.HasExited)
                {
                    child.StandardInput.Close();
                    if (!child.WaitForExit(75000))
                    {
                        child.Kill();
                        child.WaitForExit();
                    }
                }
            }
            finally { child.Dispose(); }
        }
    }
}
