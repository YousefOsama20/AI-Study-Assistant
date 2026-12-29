using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Threading.Tasks;

namespace AIStudyAssistant
{
    public partial class MainWindow
    {
        int searchVersion;
        bool asking;
        string term;

        void ResetSearch()
        {
            searchVersion++;
            Hits.Items.Clear();
            More.Visibility = Visibility.Collapsed;
            SearchNote.Text = "Search this project's pages, including text recognized in images.";
        }

        void SubmitSearch(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter) Search(null, null);
        }

        async void Search(object sender, RoutedEventArgs e) { await Guard(() => Find(false)); }
        async void NextResults(object sender, RoutedEventArgs e) { await Guard(() => Find(true)); }

        internal async Task Find(bool append)
        {
            if (!append)
            {
                ResetSearch();
                term = Query.Text.Trim();
            }
            if (String.IsNullOrEmpty(term)) { Query.Focus(); return; }
            int ticket = ++searchVersion;
            SearchNote.Text = "Searching local pages…";
            More.Visibility = Visibility.Collapsed;
            try
            {
                var result = await Api.Post<Results>("projects/" + Id + "/search",
                    new { text = term, offset = Hits.Items.Count, limit = 25 });
                if (ticket != searchVersion) return;
                foreach (Hit hit in result.results) Hits.Items.Add(hit);
                More.Visibility = ShowIf(result.results.Length == 25);
                SearchNote.Text = Hits.Items.Count == 0 ? "No matching pages. Try fewer words or check the import status."
                    : Hits.Items.Count + " matching page" + (Hits.Items.Count == 1 ? "" : "s") + " shown. Select a result to open it.";
            }
            catch { if (ticket == searchVersion) SearchNote.Text = "Search failed."; throw; }
        }

        void UpdateChat()
        {
            bool configured = ready.embeddings && ready.generation;
            ChatSetup.Visibility = ShowIf(!configured);
            Send.IsEnabled = configured && !asking;
            ChatNote.Text = !configured ? "Configure chat and embedding providers in Settings to ask questions. Keyword search works offline."
                : asking ? "Looking for an answer in your indexed documents…"
                : "Ask about this project's indexed documents. Questions and retrieved passages go to your AI providers.";
        }

        void SubmitChat(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter && Send.IsEnabled) { e.Handled = true; Ask(null, null); }
        }

        async void Ask(object sender, RoutedEventArgs e) { await Guard(AskQuestion); }

        internal async Task AskQuestion()
        {
            string prompt = Question.Text.Trim();
            if (asking || prompt.Length == 0) return;
            if (rebuildRequired)
            {
                Notify("Use Rebuild index in Library before asking a question.");
                return;
            }
            if (!Model.Documents.Any(d => d.indexed == true))
            {
                Notify("Use Index next to a document in the library before asking a question.");
                return;
            }
            int context = revision;
            asking = true;
            UpdateChat();
            try
            {
                Answer result = await Api.Post<Answer>("nlp/index/answer/" + Id, new { text = prompt, limit = 5 });
                if (revision != context) return;
                Model.Messages.Add(new ChatEntry {
                    Question = prompt, Reply = result.answer,
                    Links = result.citations != null && result.citations.Length > 0 ? result.citations : result.sources
                });
                if (Question.Text.Trim() == prompt) Question.Clear();
                RefreshSources();
                Transcript.ScrollToEnd();
            }
            finally { asking = false; UpdateChat(); }
        }

        async void OpenHit(object sender, RoutedEventArgs args)
        {
            var hit = (Hit)((Button)sender).DataContext;
            await Guard(() => Follow(hit));
        }

        internal Task Follow(Hit hit)
        {
            var doc = Model.Documents.FirstOrDefault(d => d.asset_id == hit.asset_id);
            if (doc == null) throw new InvalidOperationException("The document is no longer in this project.");
            return Read(doc, Math.Max(1, hit.page_number), hit);
        }
    }
}
