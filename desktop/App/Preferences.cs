using Microsoft.Win32;
using System;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace AIStudyAssistant
{
    public partial class MainWindow
    {
        void LoadPreferences()
        {
            if (ThemeChoice.ItemsSource == null)
            {
                ThemeChoice.ItemsSource = new[] { "System", "Light", "Dark" };
                ThemeChoice.SelectedItem = BackendClient.Preference("Theme", "System");
                SystemEvents.UserPreferenceChanged += WindowsChanged;
                Closed += delegate { SystemEvents.UserPreferenceChanged -= WindowsChanged; };
                ChatProvider.ItemsSource = new[] { "OpenAI", "OpenRouter", "Gemini", "Cohere" };
                EmbedProvider.ItemsSource = new[] { "Cohere", "OpenAI", "Gemini", "OpenRouter" };
            }
            foreach (string name in ChatProvider.Items)
                if (name.ToUpperInvariant() == BackendClient.Preference("GENERATION_BACKEND", "OPENAI"))
                    ChatProvider.SelectedItem = name;
            foreach (string name in EmbedProvider.Items)
                if (name.ToUpperInvariant() == BackendClient.Preference("EMBEDDING_BACKEND", "COHERE"))
                    EmbedProvider.SelectedItem = name;
            ChatModel.Text = BackendClient.Preference("GENERATION_MODEL_ID", "gpt-4o-mini");
            EmbedModel.Text = BackendClient.Preference("EMBEDDING_MODEL_ID", "embed-multilingual-light-v3.0");
            Dimensions.Text = BackendClient.Preference("EMBEDDING_MODEL_SIZE", "384");
            RouterLabel.Text = "OpenRouter API key - " + (BackendClient.HasKey("OPENROUTER_API_KEY") ? "Key saved" : "No key saved");
            GeminiLabel.Text = "Gemini API key - " + (BackendClient.HasKey("GEMINI_API_KEY") ? "Key saved" : "No key saved");
            RemoveRouter.IsChecked = RemoveGemini.IsChecked = false;
        }

        void ChooseProvider(object sender, SelectionChangedEventArgs args)
        {
            string provider = ChatProvider.SelectedItem as string;
            if (provider == null) return;
            string[] choices;
            switch (provider)
            {
                case "OpenRouter": choices = new[] { "openai/gpt-4o-mini", "anthropic/claude-sonnet-4" }; break;
                case "Gemini": choices = new[] { "gemini-2.5-flash" }; break;
                case "Cohere": choices = new[] { "command-a-03-2025" }; break;
                default: choices = new[] { "gpt-4o-mini" }; break;
            }
            ChatModel.ItemsSource = choices;
            ChatModel.Text = BackendClient.Preference(provider + "-model", choices[0]);
        }

        void ChooseEmbedding(object sender, SelectionChangedEventArgs args)
        {
            string provider = EmbedProvider.SelectedItem as string;
            if (provider == null) return;
            TestEmbedding.Visibility = ShowIf(provider == "OpenRouter");
            string model = "embed-multilingual-light-v3.0";
            string size = "384";
            if (provider == "OpenRouter" || provider == "OpenAI")
            {
                model = (provider == "OpenRouter" ? "openai/" : "") + "text-embedding-3-small";
                size = "1536";
            }
            if (provider == "Gemini")
            {
                model = "gemini-embedding-001";
                size = "3072";
            }
            EmbedModel.Text = BackendClient.Preference(provider + "-embedding", model);
            Dimensions.Text = BackendClient.Preference(provider + "-dimensions", size);
        }

        void SaveProviders()
        {
            int size;
            if (!Int32.TryParse(Dimensions.Text, out size) || size < 1 ||
                String.IsNullOrWhiteSpace(ChatModel.Text) || String.IsNullOrWhiteSpace(EmbedModel.Text))
                throw new InvalidOperationException("Enter both model IDs and a positive embedding dimension.");
            BackendClient.Remember("GENERATION_BACKEND", ChatProvider.Text.ToUpperInvariant());
            BackendClient.Remember("GENERATION_MODEL_ID", ChatModel.Text);
            BackendClient.Remember(ChatProvider.Text + "-model", ChatModel.Text);
            BackendClient.Remember(EmbedProvider.Text + "-embedding", EmbedModel.Text);
            BackendClient.Remember(EmbedProvider.Text + "-dimensions", Dimensions.Text);
            BackendClient.Remember("EMBEDDING_BACKEND", EmbedProvider.Text.ToUpperInvariant());
            BackendClient.Remember("EMBEDDING_MODEL_ID", EmbedModel.Text);
            BackendClient.Remember("EMBEDDING_MODEL_SIZE", Dimensions.Text);
            if (RemoveRouter.IsChecked == true || RouterKey.Password.Length > 0)
                BackendClient.SaveKey("OPENROUTER_API_KEY", RemoveRouter.IsChecked == true ? "" : RouterKey.Password);
            if (RemoveGemini.IsChecked == true || GeminiKey.Password.Length > 0)
                BackendClient.SaveKey("GEMINI_API_KEY", RemoveGemini.IsChecked == true ? "" : GeminiKey.Password);
            RouterKey.Clear();
            GeminiKey.Clear();
        }

        async void TestRouter(object sender, RoutedEventArgs e)
        {
            bool embedding = sender == TestEmbedding;
            string provider = embedding ? EmbedProvider.Text : ChatProvider.Text;
            string model = (embedding ? EmbedModel.Text : ChatModel.Text).Trim();
            if (provider != "OpenRouter" || model.Length == 0)
            {
                Notify("Select OpenRouter and enter the model ID first.");
                return;
            }
            try
            {
                string key = RouterKey.Password.Trim();
                if (key.Length == 0) key = BackendClient.ReadRouterKey();
                if (key.Length == 0) { Notify("Enter an OpenRouter key."); return; }
                object payload = new { model, max_tokens = 8,
                    messages = new[] { new { role = "user", content = "Reply OK" } } };
                if (embedding)
                {
                    var request = new System.Collections.Generic.Dictionary<string, object> {
                        { "model", model }, { "input", "Miftah connection test" }, { "encoding_format", "float" }
                    };
                    if (model.StartsWith("perplexity/", StringComparison.Ordinal)) request["input_type"] = "query";
                    payload = request;
                }
                var json = new JavaScriptSerializer();
                using (var http = new HttpClient { Timeout = TimeSpan.FromSeconds(25) })
                {
                    http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", key);
                    string endpoint = embedding ? "embeddings" : "chat/completions";
                    using (var response = await http.PostAsync("https://openrouter.ai/api/v1/" + endpoint,
                        new StringContent(json.Serialize(payload), Encoding.UTF8, "application/json")))
                    {
                        switch ((int)response.StatusCode)
                        {
                            case 200:
                                var result = json.Deserialize<RouterResponse>(await response.Content.ReadAsStringAsync());
                                if (embedding)
                                {
                                    var vector = result.data == null || result.data.Length == 0 ? null : result.data[0].embedding;
                                    if (vector == null || vector.Length == 0)
                                        Notify("The model returned no embedding.");
                                    else if (EmbedProvider.Text == provider && EmbedModel.Text.Trim() == model)
                                    {
                                        Dimensions.Text = vector.Length.ToString();
                                        Notify("Embedding test passed. " + vector.Length + " dimensions.");
                                    }
                                    break;
                                }
                                Notify(result.choices != null && result.choices.Length > 0 ? "Connection successful." : "Model returned no answer.");
                                break;
                            case 401: case 403: Notify("Invalid key or access denied."); break;
                            case 402: Notify("Insufficient OpenRouter credits."); break;
                            case 429: Notify("Rate limit reached. Try later."); break;
                            case 400: case 404: case 503: Notify("Model unavailable. Check the model ID."); break;
                            default: Notify("OpenRouter request failed."); break;
                        }
                    }
                }
            }
            catch (Exception) { Notify("Connection failed. Check your network and API key."); }
        }

        sealed class RouterResponse
        {
            public object[] choices { get; set; }
            public Embedding[] data { get; set; }
        }
        sealed class Embedding { public double[] embedding { get; set; } }

        void WindowsChanged(object sender, UserPreferenceChangedEventArgs args)
        {
            Dispatcher.InvokeAsync(() => ApplyTheme());
        }

        void ChangeTheme(object sender, SelectionChangedEventArgs args)
        {
            ApplyTheme();
            try { BackendClient.Remember("Theme", (string)ThemeChoice.SelectedItem); }
            catch (Exception) { Notify("Theme could not be saved."); }
        }

        void ApplyTheme()
        {
            string choice = ThemeChoice.SelectedItem as string;
            bool dark = choice == "Dark" || (choice == "System" &&
                Equals(Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1), 0));
            var palette = new[] {
                new[] { "OnPrimary", "#FFFFFF", "#002021" },
                new[] { "Ink", "#20272C", "#F5D9A0" }, new[] { "Muted", "#3E4949", "#BEC9C9" },
                new[] { "Surface", "#F3F6F8", "#20272C" }, new[] { "Workspace", "#FBFCFF", "#050505" },
                new[] { "Line", "#BEC9C9", "#3E4949" }, new[] { "Teal", "#237D80", "#69ADA5" },
                new[] { "Tint", "#E1EFEE", "#283233" }, new[] { "Danger", "#982F20", "#FFAC9B" },
                new[] { "StatusIdle", "#EDF2F4", "#404452" },
                new[] { "StatusReady", "#D9F2E9", "#20524D" },
                new[] { "StatusActive", "#DEEBFA", "#2B4463" },
                new[] { "StatusReview", "#FFF0D5", "#654520" },
                new[] { "StatusError", "#FDE3DD", "#672D33" },
                new[] { "CanvasBrush", "#EBF2F8", "#252D33" }
            };
            foreach (var entry in palette)
                Application.Current.Resources[entry[0]] = new SolidColorBrush((Color)ColorConverter.ConvertFromString(entry[dark ? 2 : 1]));
            Highlight(LightButton, !dark);
            Highlight(DarkButton, dark);
            UpdateNavigation();
        }

        void QuickTheme(object sender, RoutedEventArgs e)
        {
            ThemeChoice.SelectedItem = sender == LightButton ? "Light" : "Dark";
        }

        void DiscardSettings(object sender, RoutedEventArgs e)
        {
            foreach (var box in new[] { RouterKey, GeminiKey, GenerateKey, EmbedKey }) box.Clear();
            LoadSettings();
        }

        static void Highlight(Button control, bool active)
        {
            if (active)
            {
                control.Background = new SolidColorBrush(Color.FromRgb(245, 217, 160));
                control.Foreground = new SolidColorBrush(Color.FromRgb(32, 39, 44));
            }
            else
            {
                control.ClearValue(BackgroundProperty);
                control.ClearValue(ForegroundProperty);
            }
        }
    }
}
