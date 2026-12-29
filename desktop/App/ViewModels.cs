using System;
using System.ComponentModel;
using System.Windows;
using System.Windows.Media;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;

namespace AIStudyAssistant
{
    public class Observable : INotifyPropertyChanged
    {
        public event PropertyChangedEventHandler PropertyChanged;
        protected void Notify(string key)
        {
            if (PropertyChanged != null) PropertyChanged(this, new PropertyChangedEventArgs(key));
        }
    }

    public sealed class ProjectItem : Observable
    {
        public int project_id, document_count;
        public string name;
        public string Name { get { return name; } }
        public int Count { get { return document_count; } set { document_count = value; Notify("Count"); } }
    }

    public sealed class DocumentItem
    {
        public string file_id, title;
        public int asset_id;
        public long size;
        public int? page_count, image_count;
        public Job job;
        public bool processed;
        public bool? indexed;
        public bool IndexAvailable { get; set; }
        public bool RebuildRequired { get; set; }
        public bool Pdf { get { return file_id.EndsWith(".pdf", StringComparison.OrdinalIgnoreCase); } }
        public string Type { get { return Pdf ? "PDF" : "TXT"; } }
        public string Title { get { return title; } }
        public bool Active { get { return job != null && job.Active; } }
        public bool CanOpen { get { return processed && page_count.GetValueOrDefault() > 0; } }
        public string FileSize
        {
            get
            {
                return Type + " · " + (size < 1048576 ? Math.Max(1, size / 1024) + " KB" : (size / 1048576.0).ToString("0.0") + " MB");
            }
        }
        public string PageLabel { get { return page_count.HasValue ? page_count + "p" : ""; } }
        public string PageDetails
        {
            get
            {
                if (Active && job.total_pages > 0) return job.completed_pages + " / " + job.total_pages + " pages · " + job.saved_images + " images";
                if (!CanOpen) return "—";
                return page_count + (page_count == 1 ? " page" : " pages") + " · " + image_count + (image_count == 1 ? " image" : " images");
            }
        }
        public bool QuickAction { get { return Action != "Reprocess"; } }
        public bool UnknownProgress { get { return !Active || job.total_pages == 0 || job.status == "indexing"; } }
        public double Progress { get { return UnknownProgress ? 0 : 100.0 * job.completed_pages / job.total_pages; } }
        public string Subtitle { get { return Status == "Failed" ? Reason : "asset_" + asset_id + " · " + Status; } }
        public string Status
        {
            get
            {
                if (RebuildRequired && indexed == true && !Active) return "Rebuild index";
                if (job == null) return CanOpen ? "Available" : "Uploaded";
                switch (job.status)
                {
                    case "queued": return "Queued";
                    case "processing": return "Reading";
                    case "indexing": return "Indexing " + job.embedded_chunks;
                    case "awaiting_index": return job.result != null && job.result.review_pages > 0 ? "Review OCR" : "Local only";
                    case "review_needed": return "Review OCR";
                    case "failed": return "Failed";
                    case "cancelled": return "Cancelled";
                    case "indexed": return "Indexed";
                    default: return "Ready";
                }
            }
        }
        public string Action
        {
            get
            {
                if (Active) return "Cancel";
                if (job == null) return "Process";
                if (job.status == "cancelled" || job.status == "failed") return "Retry";
                if (job.status == "awaiting_index" && IndexAvailable) return "Index";
                return "Reprocess";
            }
        }
        public string Reason
        {
            get { return job == null || job.error == null ? Status : job.error.Replace('_', ' '); }
        }
    }

    public sealed class Workspace : Observable
    {
        private ProjectItem selected;
        public ProjectItem Selected
        {
            get { return selected; }
            set { selected = value; Notify("Selected"); Notify("Heading"); }
        }
        public string Heading { get { return Selected == null ? "Library" : Selected.name; } }
        public List<DocumentItem> Documents = new List<DocumentItem>();
        public ObservableCollection<ChatEntry> Messages { get; private set; }
        public Workspace() { Messages = new ObservableCollection<ChatEntry>(); }
        public IEnumerable<DocumentItem> Filter(string phrase)
        {
            return Documents.Where(d => d.title.IndexOf(phrase.Trim(), StringComparison.OrdinalIgnoreCase) >= 0);
        }
    }

    public sealed class ChatEntry
    {
        public string Question { get; set; }
        public string Reply { get; set; }
        public Hit[] Links { get; set; }
    }

    public static class Layout
    {
        public static FlowDirection Direction(string value)
        {
            foreach (char c in value ?? "")
            {
                if (!Char.IsLetter(c)) continue;
                return (c >= 0x590 && c <= 0x8ff) || (c >= 0xfb50 && c <= 0xfeff)
                    ? FlowDirection.RightToLeft : FlowDirection.LeftToRight;
            }
            return FlowDirection.LeftToRight;
        }

        public static Rect DisplayBox(PageData page, double[] bounds)
        {
            double x = bounds[0], y = bounds[1], w = bounds[2]-x, h = bounds[3]-y;
            switch (page.rotation)
            {
                case 90: return new Rect(page.source_height-y-h, x, h, w);
                case 180: return new Rect(page.source_width-x-w, page.source_height-y-h, w, h);
                case 270: return new Rect(y, page.source_width-x-w, h, w);
                default: return new Rect(x, y, w, h);
            }
        }
    }
}
