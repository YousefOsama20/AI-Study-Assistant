using System;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace AIStudyAssistant
{
    public sealed class StudyApi
    {
        public bool CleanupPending { get; private set; }
        private readonly HttpClient http;
        public StudyApi(HttpClient client) { http = client; }

        public static Task<BackendClient> Launch()
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string packaged = Path.Combine(root, "backend", "AIStudyBackend.exe");
            if (File.Exists(packaged)) return BackendClient.StartAsync(packaged);
            var folder = new DirectoryInfo(root);
            while (folder != null && !File.Exists(Path.Combine(folder.FullName, "src", "desktop.py")))
                folder = folder.Parent;
            if (folder == null) throw new FileNotFoundException("Cannot find the desktop backend.");
            string python = Environment.GetEnvironmentVariable("AISTUDY_PYTHON");
            if (String.IsNullOrEmpty(python))
                python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                                      "miniconda3", "envs", "Agent", "python.exe");
            if (!File.Exists(python)) throw new FileNotFoundException("Set AISTUDY_PYTHON to the Agent python.exe path.");
            return BackendClient.StartAsync(python, Path.Combine(folder.FullName, "src", "desktop.py"));
        }

        public Task<T> Get<T>(string path) { return Send<T>("GET", path, null); }
        public Task<T> Post<T>(string path, object data = null) { return Send<T>("POST", path, data); }

        public async Task<T> Send<T>(string method, string path, object data)
        {
            var json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
            using (var request = new HttpRequestMessage(new HttpMethod(method), path))
            {
                if (data != null)
                    request.Content = data as HttpContent ??
                        new StringContent(json.Serialize(data), Encoding.UTF8, "application/json");
                using (var response = await http.SendAsync(request).ConfigureAwait(false))
                {
                    if (method == "DELETE") CleanupPending = (int)response.StatusCode == 202;
                    string body = await response.Content.ReadAsStringAsync().ConfigureAwait(false);
                    if (!response.IsSuccessStatusCode)
                    {
                        var error = json.Deserialize<ApiError>(body.StartsWith("{") ? body : "{}");
                        string message = error.detail as string ?? error.signal ?? response.ReasonPhrase;
                        if (path.StartsWith("nlp/index/answer") && (int)response.StatusCode == 400)
                            message = "No answer available. Check that the project has indexed documents.";
                        throw new InvalidOperationException(message.Replace('_', ' '));
                    }
                    return body.Length == 0 ? default(T) : json.Deserialize<T>(body);
                }
            }
        }

        public async Task<Job> Upload(int id, string path)
        {
            string ext = Path.GetExtension(path).ToLowerInvariant();
            if (ext != ".pdf" && ext != ".txt") throw new InvalidDataException("Choose PDF or TXT files.");
            using (var form = new MultipartFormDataContent())
            {
                var part = new StreamContent(File.OpenRead(path));
                part.Headers.ContentType = new MediaTypeHeaderValue(ext == ".pdf" ? "application/pdf" : "text/plain");
                form.Add(part, "file", Path.GetFileName(path));
                return await Post<Job>("data/upload/" + id + "?auto_process=true", form);
            }
        }

        public Task<byte[]> Bytes(string path) { return http.GetByteArrayAsync(path); }
    }

    public sealed class ApiError { public object detail; public string signal; }
    public sealed class Ready
    {
        public bool ocr, embeddings, generation;
        public string language;
        public int file_limit_mb;
        public string[] ocr_languages;
    }
    public sealed class ProjectList { public ProjectItem[] projects; }
    public sealed class DocumentList { public DocumentItem[] documents; public bool requires_rebuild; }
    public sealed class Job
    {
        public int total_pages, completed_pages, saved_images, embedded_chunks, asset_id;
        public string status, error, job_id;
        public JobResult result;
        public bool Active { get { return status == "queued" || status == "processing" || status == "indexing"; } }
    }
    public sealed class JobResult { public int inserted_chunks, review_pages; }
    public sealed class PageData
    {
        public string text;
        public double width, height, source_width, source_height;
        public int rotation, page_number;
        public bool needs_ocr_review;
        public System.Collections.Generic.Dictionary<string,string> corrections;
        public Picture[] images;
        public OcrWord[] ocr_blocks;
        public TextBlockData[] text_blocks;
    }
    public sealed class TextBlockData { public string text; }
    public sealed class Picture
    {
        public string image_id, placement_id, raw_text;
        public bool needs_ocr_review;
        public double? ocr_confidence;
        public double[] bounding_box;
        public int order;
        public override string ToString() { return "Image " + order + (needs_ocr_review ? "  ·  Review" : ""); }
    }
    public sealed class OcrWord
    {
        public string text;
        public double[] bounding_box;
        public string[] placement_ids;
    }
    public sealed class Results { public Hit[] results; }
    public sealed class Answer { public string answer; public Hit[] citations, sources; }
    public sealed class Hit : Observable
    {
        bool active;
        public bool Active
        {
            get { return active; }
            set { if (active != value) { active = value; Notify("Active"); } }
        }
        public int asset_id, page_number, number;
        public string title, excerpt;
        public string[] image_ids, placement_ids;
        public string Label { get { return (number > 0 ? "[" + number + "]  " : "") + title + "   ·   Page " + page_number; } }
        public string Placement { get { return placement_ids == null ? "" : String.Join(" · ", placement_ids); } }
        public string Excerpt { get { return excerpt; } }
    }
}
