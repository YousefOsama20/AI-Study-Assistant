using Microsoft.Win32;
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace AIStudyAssistant
{
    public partial class MainWindow : Window
    {
        internal readonly Workspace Model = new Workspace();
        internal StudyApi Api;
        internal Func<Task<BackendClient>> Launcher = StudyApi.Launch;
        BackendClient host;
        Ready ready;
        readonly DispatcherTimer poll = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(900) };
        readonly DispatcherTimer banner = new DispatcherTimer { Interval = TimeSpan.FromSeconds(8) };
        bool loading, closing, done, editing, uploading, fetching;
        int revision, refresh, requests;
        string section = "Library";
        int Id { get { return Model.Selected == null ? 0 : Model.Selected.project_id; } }
        static Visibility ShowIf(bool show) { return show ? Visibility.Visible : Visibility.Collapsed; }

        public MainWindow()
        {
            InitializeComponent();
            DataContext = Model;
            SizeChanged += delegate { ArrangeWorkspace(); };
            poll.Tick += Tick;
            banner.Tick += Dismiss;
            Location.Text = BackendClient.LibraryPath;
        }

        async void Start(object sender, RoutedEventArgs e) { await Connect(); }

        async Task Connect()
        {
            if (loading || closing) return;
            loading = true;
            poll.Stop();
            Busy.Visibility = Spinner.Visibility = Visibility.Visible;
            Shell.IsEnabled = false;
            BusyTitle.Text = "Opening your library…";
            Problem.Text = "";
            RetryStart.Visibility = Visibility.Collapsed;
            try
            {
                await Disconnect();
                if (closing) return;
                host = await Launcher();
                if (closing) return;
                Api = new StudyApi(host.Http);
                ready = await Api.Get<Ready>("ready");
                SizeNote.Text = "PDF or UTF-8 TXT up to " + ready.file_limit_mb + " MB";
                ImportHint.Text = "Limit " + ready.file_limit_mb + " MB per file · " + (ready.language == "en+ar" ? "English & Arabic" : ready.language == "en" ? "English" : "Arabic") + " OCR · Automatic processing";
                Connection.Text = "Local ready";
                Dot.Fill = Brushes.MediumAquamarine;
                LoadSettings();
                await LoadProjects(Id);
                Busy.Visibility = Visibility.Collapsed;
                Shell.IsEnabled = true;
                poll.Start();
            }
            catch (Exception error)
            {
                BusyTitle.Text = "Could not open the library";
                Problem.Text = error.Message + "\nClose any other instance before retrying.";
                Spinner.Visibility = Visibility.Collapsed;
                RetryStart.Visibility = Visibility.Visible;
            }
            finally { loading = false; }
        }

        async Task Disconnect()
        {
            var previous = host;
            host = null;
            if (previous != null) await Task.Run(() => previous.Dispose());
        }

        async void Shutdown(object sender, CancelEventArgs args)
        {
            if (done) return;
            args.Cancel = true;
            if (closing) return;
            closing = true;
            poll.Stop();
            BusyTitle.Text = "Closing your library…";
            Busy.Visibility = Visibility.Visible;
            while (loading) await Task.Delay(100);
            try { await Disconnect(); }
            finally { done = true; Close(); }
        }

        async Task Guard(Func<Task> action)
        {
            requests++;
            try { await action(); }
            catch (TaskCanceledException) { Notify("Request timed out. Check the library and try again."); }
            catch (HttpRequestException) { Notify("The backend did not respond. Restart it from Settings."); }
            catch (Exception error) { Notify(error.Message); }
            finally { requests--; }
        }

        void Notify(string message)
        {
            NoticeText.Text = message;
            Notice.Visibility = Visibility.Visible;
            banner.Stop();
            banner.Start();
        }
        void Dismiss(object sender, EventArgs e) { Notice.Visibility = Visibility.Collapsed; banner.Stop(); }

        async Task LoadProjects(int desired)
        {
            var items = (await Api.Get<ProjectList>("projects")).projects;
            Projects.ItemsSource = items;
            NoProjects.Visibility = ShowIf(items.Length == 0);
            var selected = items.FirstOrDefault(p => p.project_id == desired) ?? items.FirstOrDefault();
            picking = true;
            Projects.SelectedItem = selected;
            picking = false;
            await SwitchProject(selected);
        }

        bool picking, rebuildRequired;
        void ReturnToProject(object sender, MouseButtonEventArgs args)
        {
            var item = ItemsControl.ContainerFromElement(Projects, args.OriginalSource as DependencyObject) as ListBoxItem;
            if (item != null && item.IsSelected) SetSection("Library");
        }

        async void SelectProject(object sender, SelectionChangedEventArgs args)
        {
            var selected = Projects.SelectedItem as ProjectItem;
            if (!picking && selected != null) await Guard(() => SwitchProject(selected));
        }

        internal async Task SwitchProject(ProjectItem selected)
        {
            if (book != null) CloseReader(null, null);
            revision++;
            bool changed = Id != (selected == null ? 0 : selected.project_id);
            Model.Selected = selected;
            rebuildRequired = false;
            Model.Documents.Clear();
            Filter.Clear();
            if (changed)
            {
                Model.Messages.Clear();
                Query.Clear();
                Question.Clear();
                ResetSearch();
            }
            SetSection("Library");
            ShowDocuments();
            await RefreshDocuments();
        }

        internal async Task RefreshDocuments()
        {
            int id = Id, sequence = ++refresh;
            if (Model.Selected == null) return;
            var list = await Api.Get<DocumentList>("projects/" + id + "/documents");
            if (id != Id || sequence != refresh) return;
            rebuildRequired = list.requires_rebuild;
            Model.Documents = list.documents.ToList();
            foreach (var doc in Model.Documents)
            {
                doc.IndexAvailable = ready.embeddings;
                doc.RebuildRequired = rebuildRequired;
            }
            Model.Selected.Count = list.documents.Length;
            ShowDocuments();
        }

        async void Tick(object sender, EventArgs e)
        {
            if (fetching || loading || closing) return;
            if (host != null && host.Exited)
            {
                poll.Stop();
                Connection.Text = "Backend stopped";
                Dot.Fill = Brushes.Orange;
                Notify("Backend stopped. Restart from Settings.");
                return;
            }
            if (!Model.Documents.Any(d => d.Active)) return;
            fetching = true;
            await Guard(RefreshDocuments);
            fetching = false;
        }

        void ShowDocuments()
        {
            bool any = Model.Documents.Count > 0;
            FileList.Visibility = ShowIf(any);
            RailFiles.ItemsSource = Model.Documents;
            FilterFiles(null, null);
            WelcomeText.Text = Model.Selected == null ? "Choose files to start your first project on this PC."
                : "Drop lecture PDFs or UTF-8 notes to extract text, index screenshots, and search offline.";
            UpdateHeader();
        }

        void FilterFiles(object sender, TextChangedEventArgs e)
        {
            if (Files == null) return;
            var matches = Model.Filter(Filter.Text).ToList();
            Files.ItemsSource = matches;
            EmptyFilter.Visibility = ShowIf(matches.Count == 0);
            FilterHint.Visibility = ShowIf(Filter.Text.Length == 0);
            int active = Model.Documents.Count(d => d.Active);
            FileCount.Text = matches.Count + (matches.Count == 1 ? " document" : " documents") +
                (active == 0 ? "" : " · " + active + (active == 1 ? " active job" : " active jobs"));
        }

        void UpdateHeader()
        {
            bool selected = Model.Selected != null;
            ProjectActions.Visibility = Rename.Visibility = IndexPending.Visibility = ShowIf(selected);
            IndexPending.Content = rebuildRequired ? "Rebuild index" : "Index pending";
            IndexPending.ToolTip = rebuildRequired ? "Rebuild with the selected embedding model" : "Index files waiting for embeddings";
            IndexPending.IsEnabled = rebuildRequired || Model.Documents.Any(d => d.job != null && d.job.status == "awaiting_index");
            TitleText.Text = selected ? Model.Heading + " Library" : "Document Library";
            Eyebrow.Text = selected && section != "Settings" ? "/   " + Model.Heading + "  /" : "/";
            BookTitle.Text = book != null ? book.title : section == "Settings" ? "Settings & Provider Configuration" :
                section == "Library" ? "Document Library" : section == "Chat" ? "Ask" : "Search";
            InProject.Text = "IN " + Model.Heading.ToUpperInvariant();
            if (ready != null && host != null && !host.Exited)
                Connection.Text = section == "Chat" && ready.embeddings && ready.generation ? "AI ready" : "Local ready";
            AskTitle.Text = "Ask " + Model.Heading;
            QuestionHint.Text = "Ask a question about " + Model.Heading + "…";
            int indexed = rebuildRequired ? 0 : Model.Documents.Count(d => d.indexed == true);
            AskCounts.Text = rebuildRequired ? "Rebuild index in Library" : indexed + " indexed · " + Model.Documents.Count(d => d.CanOpen && d.indexed != true) + " local only";
            UpdateNavigation();
        }

        void UpdateNavigation()
        {
            foreach (var nav in new[] { SearchNav, ChatNav, SettingsNav })
                Highlight(nav, (string)nav.Tag == section);
        }

        async void Navigate(object sender, RoutedEventArgs e)
        {
            string target = (string)((Button)sender).Tag;
            if (target == "Chat" && section == "Chat")
            {
                section = "Library";
                ArrangeWorkspace();
                UpdateHeader();
                return;
            }
            SetSection(target);
            if (section == "Chat" && book == null)
            {
                var first = Model.Documents.FirstOrDefault(d => d.CanOpen);
                if (first != null) await Guard(() => Read(first, 1));
            }
        }

        void ArrangeWorkspace()
        {
            bool chat = section == "Chat";
            bool narrow = ActualWidth < 1140;
            Rail.Width = new GridLength(narrow ? 175 : 232);
            DetailsPanel.Width = narrow ? 270 : 344;
            ChatPanel.Width = book == null ? Double.NaN : narrow ? 310 : 392;
            Grid.SetColumn(ChatPanel, book == null ? 0 : 1);
            PageRail.Visibility = ShowIf(!chat && !narrow);
            PrevButton.Content = narrow ? "‹" : "Previous";
            NextButton.Content = narrow ? "›" : "Next";
            DetailsPanel.Visibility = ShowIf(!chat);
            DocumentRail.Visibility = ShowIf(book != null || chat);
            LibraryPanel.Visibility = ShowIf(book == null && !chat && section == "Library");
            ChatPanel.Visibility = ShowIf(chat);
            SearchPanel.Visibility = ShowIf(section == "Search" && book == null);
            SettingsPanel.Visibility = ShowIf(section == "Settings");
            Reader.Visibility = ShowIf(book != null);
            BackButton.Content = section == "Search" ? "←  Results" : "←  Back";
        }

        internal void SetSection(string target)
        {
            if (Model.Selected == null && (target == "Search" || target == "Chat"))
            {
                Notify("Create a project or add a document first.");
                return;
            }
            if (book != null && target != "Chat")
                CloseReader(null, null);
            section = target;
            ArrangeWorkspace();
            UpdateHeader();
            if (target == "Search") Query.Focus();
            if (target == "Chat") { UpdateChat(); Question.Focus(); }
        }

        async void IndexAll(object sender, RoutedEventArgs e)
        {
            if (!ready.embeddings) { SetSection("Settings"); Notify("Configure embeddings to start indexing."); return; }
            int project = Id;
            if (rebuildRequired)
            {
                if (Model.Documents.Any(d => d.Active)) { Notify("Wait for imports to finish."); return; }
                string model = BackendClient.Preference("EMBEDDING_MODEL_ID", "");
                if (!await ShowMessage("Rebuild index", "Send this project's stored text to the configured embedding provider " +
                    "to rebuild the index with " + model + "? Provider fees may apply.", "Rebuild index")) return;
                IndexPending.IsEnabled = false;
                await Guard(async () => {
                    Notify("Rebuilding the project index…");
                    await Api.Post<object>("nlp/index/push/" + project, new { do_reset = 1 });
                    await RefreshDocuments();
                    Notify("Index rebuilt.");
                });
                UpdateHeader();
                return;
            }
            IndexPending.IsEnabled = false;
            await Guard(async () => {
                foreach (var item in Model.Documents.Where(d => d.Action == "Index").ToList())
                {
                    if (Id != project) break;
                    await RunJob(item);
                }
            });
            UpdateHeader();
        }

        void ClearChat(object sender, RoutedEventArgs e)
        {
            revision++;
            Model.Messages.Clear();
            ReaderSources.ItemsSource = null;
            SourceHint.Visibility = Visibility.Visible;
        }

        TaskCompletionSource<bool> decision;

        Task<bool> ShowMessage(string title, string message, string action)
        {
            decision = new TaskCompletionSource<bool>();
            DialogTitle.Text = title;
            DialogMessage.Text = message;
            DialogMessage.Visibility = Visibility.Visible;
            ProjectName.Visibility = Visibility.Collapsed;
            CancelDialog.Visibility = ShowIf(action != "Close");
            Confirm.Content = action;
            Confirm.IsDefault = false;
            Shade.Visibility = Visibility.Visible;
            Shell.IsEnabled = false;
            if (CancelDialog.IsVisible) CancelDialog.Focus();
            else Confirm.Focus();
            return decision.Task;
        }

        void ProjectDialog(bool rename)
        {
            editing = rename;
            DialogTitle.Text = rename ? "Rename project" : "New project";
            ProjectName.Text = rename ? Model.Heading : "";
            Confirm.Content = rename ? "Save" : "Create project";
            Shade.Visibility = Visibility.Visible;
            Shell.IsEnabled = false;
            ProjectName.Focus();
            ProjectName.SelectAll();
        }

        void NewProject(object sender, RoutedEventArgs e) { ProjectDialog(false); }
        void RenameProject(object sender, RoutedEventArgs e) { ProjectDialog(true); }
        void DismissDialog(object sender, RoutedEventArgs e)
        {
            Shade.Visibility = Visibility.Collapsed;
            Shell.IsEnabled = true;
            ProjectName.Visibility = CancelDialog.Visibility = Visibility.Visible;
            DialogMessage.Visibility = Visibility.Collapsed;
            Confirm.IsDefault = true;
            var pending = decision;
            decision = null;
            if (pending != null) pending.TrySetResult(sender == Confirm);
        }

        internal async Task SetName(string name, bool rename)
        {
            var created = await Api.Send<ProjectItem>(rename ? "PATCH" : "POST",
                rename ? "projects/" + Id : "projects", new { name = name.Trim() });
            await LoadProjects(created.project_id);
        }

        async void SaveProject(object sender, RoutedEventArgs e)
        {
            if (decision != null) { DismissDialog(sender, e); return; }
            if (String.IsNullOrWhiteSpace(ProjectName.Text)) { ProjectName.Focus(); return; }
            Confirm.IsEnabled = false;
            try
            {
                await SetName(ProjectName.Text, editing);
                DismissDialog(null, null);
            }
            catch (Exception ex) { DialogTitle.Text = ex.Message; }
            finally { Confirm.IsEnabled = true; }
        }

        void ChooseFiles(object sender, RoutedEventArgs e)
        {
            var picker = new OpenFileDialog { Multiselect = true, Filter = "Study documents|*.pdf;*.txt" };
            if (picker.ShowDialog(this) == true) ImportPaths(picker.FileNames);
        }
        void FileOver(object sender, DragEventArgs e)
        {
            if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
            e.Effects = Shell.IsEnabled && Shell.IsVisible && !uploading ? DragDropEffects.Copy : DragDropEffects.None;
            DropZone.Visibility = ShowIf(e.Effects == DragDropEffects.Copy);
            e.Handled = true;
        }
        void FileLeave(object sender, DragEventArgs e) { DropZone.Visibility = Visibility.Collapsed; }
        void FileDrop(object sender, DragEventArgs e)
        {
            FileLeave(null, e);
            if (Shell.IsEnabled && Shell.IsVisible && e.Data.GetDataPresent(DataFormats.FileDrop))
                ImportPaths((string[])e.Data.GetData(DataFormats.FileDrop));
        }
        async void ImportPaths(string[] paths)
        {
            if (uploading) return;
            uploading = true;
            try { await Guard(() => UploadFiles(paths)); }
            finally { uploading = false; }
        }

        internal async Task UploadFiles(string[] paths)
        {
            var allowed = paths.Where(p => File.Exists(p) &&
                new[] { ".pdf", ".txt" }.Contains(Path.GetExtension(p).ToLowerInvariant())).ToArray();
            if (allowed.Length == 0) throw new InvalidDataException("Choose PDF or TXT files.");
            if (Model.Selected == null) await SetName("My studies", false);
            if (book != null) CloseReader(null, null);
            SetSection("Library");
            Filter.Clear();
            int id = Id;
            var failures = new System.Collections.Generic.List<string>();
            foreach (string path in allowed)
            {
                try { await Api.Upload(id, path); }
                catch (Exception ex) { failures.Add(Path.GetFileName(path) + " — " + ex.Message); }
                if (Id == id) await RefreshDocuments();
            }
            if (allowed.Length < paths.Length) failures.Add("Unsupported files were skipped.");
            if (failures.Count > 0) Notify(String.Join("\n", failures.Take(4)));
        }

        async void JobAction(object sender, RoutedEventArgs e)
        {
            var item = (DocumentItem)((FrameworkElement)sender).DataContext;
            await Guard(() => RunJob(item));
        }

        internal async Task RunJob(DocumentItem item)
        {
            int id = Id;
            if (item.Action == "Index" && rebuildRequired)
            {
                Notify("Use Rebuild index for this project first.");
                return;
            }
            if (item.Action == "Index" && !ready.embeddings)
            {
                Notify("Configure embeddings in Settings to index documents. Offline search is already available.");
                return;
            }
            if (item.Active || item.Action == "Retry" || item.Action == "Index")
                await Api.Post<Job>("data/jobs/" + id + "/" + item.job.job_id + (item.Active ? "/cancel" : "/retry"));
            else
                await Api.Post<Job>("data/jobs/" + id, new { file_id = item.file_id });
            await RefreshDocuments();
        }

        async void DeleteDocument(object sender, RoutedEventArgs e)
        {
            var item = (DocumentItem)((FrameworkElement)sender).DataContext;
            await ConfirmRemoval(Id, item, "the imported copy of " + item.title + " and its OCR, corrections and search data");
        }

        async void DeleteProject(object sender, RoutedEventArgs e)
        {
            var project = ((FrameworkElement)sender).DataContext as ProjectItem ?? Model.Selected;
            if (project == null) return;
            await ConfirmRemoval(project.project_id, null, project.name + " (" + project.Count +
                " files) including all imported copies, extracted images, OCR, corrections and indexes");
        }

        async Task ConfirmRemoval(int project, DocumentItem item, string description)
        {
            if (uploading) { Notify("Wait for upload to finish."); return; }
            string action = item == null ? "Delete project" : "Delete file";
            if (!await ShowMessage(action, "Delete " + description + "? Original source files are kept.", action)) return;
            await Guard(async () => {
                string path = "projects/" + project;
                if (item != null) path += "/documents/" + item.asset_id;
                await Api.Send<object>("DELETE", path, null);
                if (project == Id)
                {
                    revision++;
                    ResetSearch();
                    Model.Messages.Clear();
                    if (Reader.IsVisible) CloseReader(null, null);
                }
                await LoadProjects(Id);
                if (Api.CleanupPending) Notify("Removed. Close open files and use Settings > Retry cleanup.");
            });
        }

        async void RetryCleanup(object sender, RoutedEventArgs e)
        {
            await Guard(async () => {
                await Api.Post<object>("projects/cleanup/retry");
                Notify("Cleanup complete.");
            });
        }

        async void About(object sender, RoutedEventArgs e)
        {
            await ShowMessage("About Miftah", "Miftah 0.1.0\nLocal study library with English and Arabic OCR", "Close");
        }

        void LoadSettings()
        {
            LoadPreferences();
            Both.IsChecked = ready.language == "en+ar";
            Arabic.IsChecked = ready.language == "ar";
            English.IsChecked = ready.language == "en";
            OcrStatus.Text = ready.ocr ? "Tesseract ready   ·   Installed packs: " + String.Join(", ", ready.ocr_languages)
                                      : "OCR unavailable. Check Tesseract and the selected language packs.";
            EmbedStatus.Text = BackendClient.HasKey("COHERE_API_KEY") ? "Key saved" : "No key saved";
            GenerateStatus.Text = BackendClient.HasKey("OPENAI_API_KEY") ? "Key saved" : "No key saved";
            ClearEmbed.IsChecked = ClearGenerate.IsChecked = false;
        }
        void OpenFolder(object sender, RoutedEventArgs e)
        {
            Process.Start(new ProcessStartInfo(BackendClient.LibraryPath) { UseShellExecute = true });
        }
        async void SaveSettings(object sender, RoutedEventArgs e)
        {
            if (uploading || requests != 0 || Model.Documents.Any(d => d.Active))
            {
                Notify("Wait for the current request or import to finish.");
                return;
            }
            await Guard(async () => {
                SaveProviders();
                BackendClient.Language = Arabic.IsChecked == true ? "ar" : English.IsChecked == true ? "en" : "en+ar";
                if (ClearEmbed.IsChecked == true || EmbedKey.Password.Length > 0)
                    BackendClient.SaveKey("COHERE_API_KEY", ClearEmbed.IsChecked == true ? "" : EmbedKey.Password);
                if (ClearGenerate.IsChecked == true || GenerateKey.Password.Length > 0)
                    BackendClient.SaveKey("OPENAI_API_KEY", ClearGenerate.IsChecked == true ? "" : GenerateKey.Password);
                EmbedKey.Clear();
                GenerateKey.Clear();
                await Connect();
                if (Shell.IsEnabled) { SetSection("Settings"); Notify("Settings saved."); }
            });
        }

        void Orient(object sender, RoutedEventArgs e)
        {
            var block = (TextBlock)sender;
            block.FlowDirection = Layout.Direction(block.Text);
        }
        void InputDirection(object sender, TextChangedEventArgs e)
        {
            var input = (TextBox)sender;
            input.FlowDirection = Layout.Direction(input.Text);
        }
        void Shortcut(object sender, KeyEventArgs e)
        {
            if (loading || closing || Busy.IsVisible) return;
            if (Shade.IsVisible) { if (e.Key == Key.Escape) DismissDialog(null, null); return; }
            bool ctrl = (Keyboard.Modifiers & ModifierKeys.Control) != 0;
            if (ctrl && e.Key == Key.K) SetSection("Search");
            else if (ctrl && e.Key == Key.O) ChooseFiles(null, null);
            else if (ctrl && e.Key == Key.N) NewProject(null, null);
            else if (Reader.IsVisible)
            {
                if (e.Key == Key.Escape) CloseReader(null, null);
                else if (e.Key == Key.PageDown) Next(null, null);
                else if (e.Key == Key.PageUp) Previous(null, null);
                else if (ctrl && (e.Key == Key.Add || e.Key == Key.OemPlus)) Larger(null, null);
                else if (ctrl && (e.Key == Key.Subtract || e.Key == Key.OemMinus)) Smaller(null, null);
                else return;
            }
            else return;
            e.Handled = true;
        }
    }
}
