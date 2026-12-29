using System.Runtime.CompilerServices;
using System.Windows;
[assembly: InternalsVisibleTo("AIStudyAssistant.Tests")]
namespace AIStudyAssistant
{
    public partial class App : Application
    {
        protected override void OnStartup(StartupEventArgs e)
        {
            base.OnStartup(e);
            if (MainWindow == null) new MainWindow().Show();
        }
    }
}
