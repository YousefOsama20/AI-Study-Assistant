using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;

namespace AIStudyAssistant
{
    public partial class MainWindow
    {
        readonly Dictionary<int, BitmapImage> nearby = new Dictionary<int, BitmapImage>();
        DocumentItem book;
        PageData page;
        int current, generation;
        double zoom = 1;
        bool changingPage;

        string DocPath(DocumentItem doc) { return "projects/" + Id + "/documents/" + doc.asset_id; }

        static BitmapImage Decode(byte[] data, int width = 0)
        {
            using (var stream = new MemoryStream(data))
            {
                var bitmap = new BitmapImage();
                bitmap.BeginInit();
                bitmap.CacheOption = BitmapCacheOption.OnLoad;
                if (width > 0) bitmap.DecodePixelWidth = width;
                bitmap.StreamSource = stream;
                bitmap.EndInit();
                bitmap.Freeze();
                return bitmap;
            }
        }

        async void OpenFile(object sender, RoutedEventArgs e)
        {
            var item = (DocumentItem)((Button)sender).DataContext;
            await Guard(() => Read(item, 1));
        }

        internal async Task Read(DocumentItem item, int number, Hit source = null)
        {
            if (item == null || !item.CanOpen || number < 1 || number > item.page_count)
                throw new InvalidOperationException("This page is unavailable. Process the document and try again.");
            int ticket = ++generation;
            if (book != item) { nearby.Clear(); zoom = 1; }
            book = item;
            current = number;
            page = null;
            ArrangeWorkspace();
            UpdateHeader();
            BookTitle.Text = item.title;
            PageBox.Text = number.ToString();
            PageTotal.Text = "/ " + item.page_count;
            Paper.Visibility = Visibility.Hidden;
            Overlay.Children.Clear();
            ImagePanel.Visibility = Visibility.Collapsed;
            Review.Text = "Loading page…";
            Thumbnails.Children.Clear();
            PageText.Clear();
            ImagePreview.Source = Preview.Source = null;
            Inspector.ScrollToTop();
            PageScroll.ScrollToHome();
            string path = DocPath(item) + "/pages/";
            foreach (int key in nearby.Keys.Where(n => Math.Abs(n-number) > 2).ToArray()) nearby.Remove(key);
            var data = await Api.Get<PageData>(path + number);
            if (ticket != generation) return;
            if (item.Pdf)
            {
                BitmapImage bitmap;
                if (!nearby.TryGetValue(number, out bitmap))
                {
                    byte[] buffer = await Api.Bytes(path + number + "/preview");
                    bitmap = await Task.Run(() => Decode(buffer));
                    if (ticket != generation) return;
                    nearby[number] = bitmap;
                }
                Preview.Source = bitmap;
                if (data.width <= 0 || data.height <= 0)
                {
                    data.width = bitmap.PixelWidth;
                    data.height = bitmap.PixelHeight;
                }
            }
            page = data;
            PrevButton.IsEnabled = current > 1;
            NextButton.IsEnabled = current < book.page_count;
            RefreshSources();
            foreach (var message in Model.Messages)
                foreach (var hit in message.Links ?? new Hit[0])
                    hit.Active = hit == source;
            SelectTab(data.images != null && data.images.Length > 0 ? "Images" : "Text");
            LoadEquation("");
            PlainPage.Visibility = ShowIf(!item.Pdf);
            PlainPage.Text = item.Pdf ? "" : data.text;
            PlainPage.FlowDirection = Layout.Direction(PlainPage.Text);
            NativeOnly.IsChecked = false;
            NativeOnly.Visibility = ShowIf(data.text_blocks != null && data.ocr_blocks != null);
            PageText.Text = data.text;
            ImageTab.Content = data.images != null && data.images.Length > 0 ? "Images" : "OCR";
            Review.Text = data.needs_ocr_review ? "Review the recognized text against the original." :
                (data.ocr_blocks != null && data.ocr_blocks.Length > 0 ? "Text recognition complete" : "");
            Review.SetResourceReference(TextBlock.ForegroundProperty, data.needs_ocr_review ? "Danger" : "Teal");
            var images = data.images ?? new Picture[0];
            ImagePanel.Visibility = ShowIf(images.Length > 0);
            changingPage = true;
            Pictures.ItemsSource = images;
            Picture choice = null;
            if (source != null)
            {
                choice = images.FirstOrDefault(p => (source.placement_ids ?? new string[0]).Contains(p.placement_id))
                    ?? images.FirstOrDefault(p => (source.image_ids ?? new string[0]).Contains(p.image_id));
                if (choice == null && source.number == 0 && !String.IsNullOrEmpty(term))
                {
                    var words = Regex.Split(term, @"\W+").Where(s => s.Length > 0).ToArray();
                    choice = images.OrderByDescending(p => words.Count(w => ContainsText(p.raw_text,w))).FirstOrDefault();
                    string found = words.FirstOrDefault(w => ContainsText(data.text,w));
                    if (found != null)
                    {
                        PageText.IsInactiveSelectionHighlightEnabled = true;
                        PageText.Select(data.text.IndexOf(found, StringComparison.OrdinalIgnoreCase), found.Length);
                    }
                }
            }
            Pictures.SelectedItem = choice ?? images.FirstOrDefault();
            changingPage = false;
            Paper.Visibility = Visibility.Visible;
            SizePaper();
            CreateThumbnails(ticket, path);
            await ShowImage();
        }

        static bool ContainsText(string text, string word)
        {
            return !String.IsNullOrEmpty(text) && text.IndexOf(word, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        async void CreateThumbnails(int ticket, string path)
        {
            int start = Math.Max(1, Math.Min(current - 2, book.page_count.Value - 4));
            int end = Math.Min(start + 4, book.page_count.Value);
            var slots = new Dictionary<int, Image>();
            for (int i = start; i <= end; i++)
            {
                var content = new StackPanel();
                var image = new Image { Width = 56, Height = 78, Stretch = Stretch.Uniform };
                if (book.Pdf) { content.Children.Add(image); slots.Add(i, image); }
                content.Children.Add(new TextBlock { Text = i.ToString(), HorizontalAlignment = HorizontalAlignment.Center });
                var button = new Button { Tag = i, Margin = new Thickness(0,4,0,4), Padding = new Thickness(5),
                    Content = content, BorderThickness = new Thickness(2) };
                if (current == i) button.SetResourceReference(Button.BorderBrushProperty, "Teal");
                button.Click += (s,e) => Move((int)((Button)s).Tag);
                Thumbnails.Children.Add(button);
                if (current == i) button.Loaded += (s,e) => ((Button)s).BringIntoView();
            }
            foreach (int i in slots.Keys.OrderBy(n => Math.Abs(n - current)))
            {
                try
                {
                    if (generation != ticket) return;
                    if (nearby.ContainsKey(i)) slots[i].Source = nearby[i];
                    else
                    {
                        byte[] bytes = await Api.Bytes(path + i + "/preview?thumbnail=true");
                        if (generation != ticket) return;
                        slots[i].Source = await Task.Run(() => Decode(bytes, 152));
                    }
                }
                catch (Exception) { /* Page buttons remain usable if a thumbnail is unavailable. */ }
            }
        }

        void SizePaper()
        {
            if (page == null) return;
            double width = Math.Max(180, PageScroll.ViewportWidth - 40) * zoom;
            Paper.Width = width;
            Paper.Height = book.Pdf ? width * page.height / page.width : Double.NaN;
            PlainPage.FontSize = 16 * zoom;
            ZoomLabel.Content = zoom == 1 ? "Fit" : Math.Round(zoom * 100) + "%";
            Draw();
        }

        void ChangeText(object sender, RoutedEventArgs e)
        {
            if (page == null) return;
            PageText.Text = NativeOnly.IsChecked == true && page.text_blocks != null
                ? String.Join("\n", page.text_blocks.Select(block => block.text.TrimEnd())) : page.text;
            if (String.IsNullOrWhiteSpace(PageText.Text)) PageText.Text = "No text on this layer.";
        }

        void ResizePaper(object sender, ScrollChangedEventArgs e)
        {
            if (e.ViewportWidthChange != 0) SizePaper();
        }
        void Smaller(object sender, RoutedEventArgs e) { zoom = Math.Max(0.5, zoom - 0.25); SizePaper(); }
        void Larger(object sender, RoutedEventArgs e) { zoom = Math.Min(3.5, zoom + 0.25); SizePaper(); }
        void Fit(object sender, RoutedEventArgs e) { zoom = 1; SizePaper(); }
        void Repaint(object sender, RoutedEventArgs e) { Draw(); }

        void Draw()
        {
            Overlay.Children.Clear();
            if (page == null || !book.Pdf) return;
            var selected = Pictures.SelectedItem as Picture;
            if (Mark.IsChecked == true)
            {
                var highlighter = new SolidColorBrush(Color.FromArgb(92, 248, 197, 83));
                foreach (var word in page.ocr_blocks ?? new OcrWord[0])
                {
                    if (selected != null && word.placement_ids != null && word.placement_ids.Length > 0
                        && !word.placement_ids.Contains(selected.placement_id)) continue;
                    var rect = Box(word.bounding_box);
                    rect.Fill = highlighter;
                    rect.IsHitTestVisible = false;
                }
            }
            foreach (Picture picture in page.images ?? new Picture[0])
            {
                var frame = Box(picture.bounding_box);
                frame.Fill = Brushes.Transparent;
                if (selected == picture) frame.SetResourceReference(Shape.StrokeProperty, "Teal");
                frame.StrokeThickness = 2;
                frame.ToolTip = picture.ToString();
                frame.Cursor = Cursors.Hand;
                frame.MouseLeftButtonDown += (s,e) => Pictures.SelectedItem = picture;
            }
        }

        Rectangle Box(double[] bounds)
        {
            var display = Layout.DisplayBox(page, bounds);
            double scale = Paper.Width / page.width;
            var rect = new Rectangle { Width = display.Width * scale, Height = display.Height * scale };
            Canvas.SetLeft(rect, display.Left * scale);
            Canvas.SetTop(rect, display.Top * scale);
            Overlay.Children.Add(rect);
            return rect;
        }

        async void SelectPicture(object sender, SelectionChangedEventArgs e)
        {
            if (!changingPage) await Guard(ShowImage);
        }

        async Task ShowImage()
        {
            var picture = Pictures.SelectedItem as Picture;
            if (picture == null || page == null) return;
            LoadEquation(picture.placement_id);
            Draw();
            ImagePreview.Source = null;
            Recognized.Text = String.IsNullOrWhiteSpace(picture.raw_text) ? "No text detected" : picture.raw_text;
            Confidence.Text = (picture.ocr_confidence.HasValue ? picture.ocr_confidence.Value.ToString("P0") + " confidence" : "OCR unavailable")
                + (picture.needs_ocr_review ? "  ·  Review" : "");
            int ticket = generation;
            var bytes = await Api.Bytes("data/images/" + Id + "/" + Uri.EscapeDataString(book.file_id) + "/" + picture.image_id);
            var bitmap = await Task.Run(() => Decode(bytes, 520));
            if (ticket == generation && picture == Pictures.SelectedItem) ImagePreview.Source = bitmap;
        }

        void RefreshSources()
        {
            var links = Model.Messages.SelectMany(m => m.Links ?? new Hit[0]).ToArray();
            ReaderSources.ItemsSource = links;
            SourceHint.Visibility = ShowIf(links.Length == 0);
        }

        void ChooseTab(object sender, RoutedEventArgs e)
        {
            SelectTab((string)((Button)sender).Tag);
        }

        void SelectTab(string tab)
        {
            foreach (var button in new[] { TextTab, ImageTab, SourceTab })
            {
                bool selected = (string)button.Tag == tab;
                button.SetResourceReference(ForegroundProperty, selected ? "Teal" : "Muted");
                if (selected) button.SetResourceReference(BorderBrushProperty, "Teal");
                else button.ClearValue(BorderBrushProperty);
            }
            TextPane.Visibility = ShowIf(tab == "Text");
            EvidencePane.Visibility = ShowIf(tab == "Images");
            SourcePane.Visibility = ShowIf(tab == "Sources");
        }

        void LoadEquation(string key)
        {
            string saved;
            Equation.Text = page.corrections != null && page.corrections.TryGetValue(key, out saved) ? saved : "";
        }

        async void SaveEquation(object sender, RoutedEventArgs e)
        {
            var picture = Pictures.SelectedItem as Picture;
            var source = page;
            string key = picture == null ? "" : picture.placement_id;
            string value = Equation.Text.Trim();
            await Guard(async () => {
                var result = await Api.Post<PageData>(DocPath(book) + "/pages/" + current + "/equation",
                    new { placement_id = key, corrected = value });
                if (page != source) return;
                page.corrections[key] = value;
                page.text = result.text;
                NativeOnly.IsChecked = false;
                PageText.Text = result.text;
                Notify("Equation saved.");
            });
        }

        void Previous(object sender, RoutedEventArgs e) { Move(current - 1); }
        void Next(object sender, RoutedEventArgs e) { Move(current + 1); }
        async void Move(int number)
        {
            if (number >= 1 && number <= book.page_count) await Guard(() => Read(book, number));
            else PageBox.Text = current.ToString();
        }
        void GoPage(object sender, KeyEventArgs e)
        {
            if (e.Key != Key.Enter) return;
            int number;
            if (Int32.TryParse(PageBox.Text, out number)) Move(number);
            else PageBox.Text = current.ToString();
        }

        internal void CloseReader(object sender, RoutedEventArgs e)
        {
            generation++;
            page = null;
            book = null;
            nearby.Clear();
            Preview.Source = ImagePreview.Source = null;
            Pictures.ItemsSource = null;
            Thumbnails.Children.Clear();
            Overlay.Children.Clear();
            if (section == "Chat") section = "Library";
            Reader.Visibility = Visibility.Collapsed;
            ArrangeWorkspace();
            UpdateHeader();
        }
    }
}
