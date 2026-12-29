using AIStudyAssistant;
using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

class DesktopTests
{
    static string folder;
    static int result = 1;

    [STAThread]
    static int Main(string[] args)
    {
        folder = Path.Combine(Path.GetTempPath(), "StudyTest-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        Environment.SetEnvironmentVariable("AISTUDY_DATA_DIR", folder);
        var app = new App();
        app.InitializeComponent();
        app.ShutdownMode = ShutdownMode.OnMainWindowClose;
        var window = new MainWindow {
            ShowInTaskbar = false, WindowStartupLocation = WindowStartupLocation.Manual,
            Left = -4000, Top = -4000
        };
        if (args.Length == 2 && args[0] == "--package")
        {
            var endpoint = new Uri(Environment.GetEnvironmentVariable("OPENAI_API_URL"));
            Check(endpoint.IsLoopback, "test provider must run locally");
            foreach (string file in new[] { "Physics notes.pdf", "ملخص.txt" })
                File.Copy(Path.Combine(args[1], file), Path.Combine(folder, file));
            BackendClient.SaveKey("OPENAI_API_KEY", "local-test-only");
        }
        else
        {
            window.Launcher = () => BackendClient.StartAsync(Environment.GetEnvironmentVariable("AISTUDY_PYTHON"),
                Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "..", "FixtureHost.py")));
        }
        window.ContentRendered += Run;
        app.Run(window);
        if (result == 0 && Path.GetDirectoryName(folder) == Path.GetTempPath().TrimEnd(Path.DirectorySeparatorChar)
            && Path.GetFileName(folder).StartsWith("StudyTest-")) Directory.Delete(folder, true);
        return result;
    }

    static void Check(bool pass, string message)
    {
        if (!pass) throw new Exception("Check failed: " + message);
    }

    static async Task Capture(MainWindow w, string name)
    {
        string path = Environment.GetEnvironmentVariable("AISTUDY_TEST_SNAPSHOTS");
        if (String.IsNullOrEmpty(path)) return;
        Directory.CreateDirectory(path);
        await Task.Delay(250);
        w.UpdateLayout();
        var grid = (FrameworkElement)w.Content;
        var bitmap = new RenderTargetBitmap((int)grid.ActualWidth, (int)grid.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        bitmap.Render(grid);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(bitmap));
        using (var stream = File.Create(Path.Combine(path, name + ".png"))) png.Save(stream);
    }

    static async void Run(object sender, EventArgs args)
    {
        var w = (MainWindow)sender;
        w.ContentRendered -= Run;
        try
        {
            var page = new PageData { rotation=90, source_width=300, source_height=600 };
            Check(Layout.DisplayBox(page, new double[] { 10,20,40,60 }) == new Rect(540,10,40,30), "rotated OCR");
            Check(Layout.Direction("علوم") == FlowDirection.RightToLeft, "RTL");
            for (int i = 0; i < 950 && !w.Shell.IsEnabled && !w.RetryStart.IsVisible; i++) await Task.Delay(100);
            Check(w.Shell.IsEnabled, "startup " + w.Problem.Text);
            await Capture(w, "start");
            await w.SetName("Science", false);
            await w.SetName("Physics", true);
            Check(w.Model.Heading == "Physics", "project rename");
            await w.UploadFiles(new[] { Path.Combine(folder,"Physics notes.pdf"), Path.Combine(folder,"ملخص.txt") });
            for (int i = 0; i < 300 && w.Model.Documents.Any(d => d.Active); i++)
            {
                await Task.Delay(200);
                await w.RefreshDocuments();
            }
            Check(w.Model.Documents.Count == 2, "upload " + w.NoticeText.Text);
            await Capture(w,"files");
            var pdf = w.Model.Documents.Single(d => d.Pdf);
            Check(pdf.job.saved_images == 1, "saved image progress");
            Check(pdf.page_count == 2 && pdf.image_count == 1 && pdf.indexed == true, "indexed PDF " + pdf.Reason);
            Check(w.Model.Documents.Any(d => d.title == "ملخص.txt"), "Arabic filename");
            w.SetSection("Search");
            w.Query.Text = "482";
            await w.Find(false);
            Check(w.Hits.Items.Count == 1, "offline OCR search");
            await Capture(w,"search");
            await w.Follow((Hit)w.Hits.Items[0]);
            Check(w.PageBox.Text == "2" && w.Overlay.Children.Count > 1 && w.Recognized.Text.Contains("482"), "source placement");
            await Capture(w,"reader");
            w.NativeOnly.IsChecked = true;
            w.NativeOnly.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
            Check(w.PageText.Text.Contains("Solar energy") && !w.PageText.Text.Contains("482"), "native text only");
            Check(w.PageScroll.ScrollableWidth == 0, "fit width");
            await w.Read(pdf, 1);
            Check(w.PageText.Text.Contains("Course introduction") && w.Overlay.Children.Count == 0, "native page");
            w.CloseReader(null,null);
            w.SetSection("Chat");
            w.Question.Text = "Which lab is in room 482?";
            await w.AskQuestion();
            var answer = w.Model.Messages.Single();
            Check(answer.Reply.Contains("482") && answer.Links.Single().page_number == 2, "answer citation");
            await Capture(w, "chat");
            await w.Follow(answer.Links.Single());
            Check(w.ImagePreview.Source != null && w.PageText.Text.Contains("482"), "image citation");
            w.CloseReader(null,null);
            w.SetSection("Settings");
            await Capture(w, "settings");
            w.English.IsChecked = true;
            w.ClearGenerate.IsChecked = true;
            w.Launcher = StudyApi.Launch;
            w.SavePreferences.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
            for (int i = 0; i < 950 && !w.Shell.IsEnabled && !w.RetryStart.IsVisible; i++) await Task.Delay(100);
            Check(w.Shell.IsEnabled, "offline restart " + w.Problem.Text);
            var state = await w.Api.Get<Ready>("ready");
            Check(state.ocr && state.language == "en" && !state.embeddings && !state.generation, "offline settings");
            w.SetSection("Search");
            w.Query.Text = "الموجات";
            await w.Find(false);
            Check(w.Hits.Items.Count == 1, "offline Arabic search after restart");
            await w.Follow((Hit)w.Hits.Items[0]);
            Check(w.PageText.FlowDirection == FlowDirection.RightToLeft, "RTL document");
            w.CloseReader(null,null);
            Console.WriteLine("WPF integration passed: imports, OCR, RTL, search, page and image navigation, cited answer.");
            result = 0;
        }
        catch (Exception ex) { Console.Error.WriteLine(ex); Console.Error.WriteLine(folder); }
        finally { w.Close(); }
    }
}
