// Windows x64 desktop host. The editor is the same local site used in a browser.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("openDEO")]
[assembly: AssemblyProduct("openDEO")]
[assembly: AssemblyVersion("0.6.0.0")]
[assembly: AssemblyInformationalVersion("0.6.0")]

internal sealed class StudioWindow : Form
{
    private static readonly string support = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    private static readonly string previous = PreviousDirectory();
    private readonly string data = Path.Combine(support, "openDEO");

    private static string PreviousDirectory()
    {
        var path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "openDEOData", "previous-library.txt");
        if (!File.Exists(path)) return null;
        var name = File.ReadAllText(path).Trim();
        return Regex.IsMatch(name, @"\A[A-Za-z0-9]+\z") ? Path.Combine(support, name) : null;
    }

    private static bool HasData(string directory)
    {
        if (directory == null) return false;
        return Directory.Exists(Path.Combine(directory, "projects")) || File.Exists(Path.Combine(directory, ".env"));
    }
    private readonly Label message = new Label();
    private readonly HashSet<CoreWebView2DownloadOperation> transfers = new HashSet<CoreWebView2DownloadOperation>();
    private Process child;
    private string address;
    private volatile string lastError;
    private bool serviceRunning;
    private bool closing;
    private bool fallback;
    private bool CanShowEditor => serviceRunning && !closing && !fallback;

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    [STAThread]
    private static void Main()
    {
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new StudioWindow());
    }

    private StudioWindow()
    {
        Text = "openDEO";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(660, 480);
        var bounds = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1420, bounds.Width - 52), Math.Min(950, bounds.Height - 54));
        BackColor = Color.FromArgb(250, 250, 250);
        ForeColor = Color.FromArgb(25, 26, 28);
        Font = new Font("Microsoft YaHei UI", 10);

        // Local media paths can be absolute. Never relocate a project library.
        if (!HasData(data) && HasData(previous)) data = previous;
        message.Dock = DockStyle.Fill;
        message.TextAlign = ContentAlignment.MiddleCenter;
        message.Text = "正在启动 openDEO…";
        message.Padding = new Padding(24);
        Controls.Add(message);
        Shown += Start;
        FormClosing += Stop;
    }

    private void ShowStatus(string text)
    {
        message.Text = text;
        message.Visible = true;
        message.BringToFront();
    }

    private void Open(string target)
    {
        try { Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }); }
        catch (Exception ex) { MessageBox.Show(this, ex.Message, "openDEO"); }
    }

    private Process Launch()
    {
        var app = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "openDEOData");
        var python = Path.Combine(app, "runtime", "python.exe");
        var tools = Path.Combine(app, "tools");
        if (!File.Exists(python) || !File.Exists(Path.Combine(tools, "ffmpeg.exe")) ||
            !File.Exists(Path.Combine(tools, "ffprobe.exe")))
            throw new FileNotFoundException("请完整解压 openDEO，保留程序旁的 openDEOData 文件夹。");
        var info = new ProcessStartInfo(python, "-u -m va.studio.desktop") {
            WorkingDirectory = data,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        var env = info.EnvironmentVariables;
        env.Remove("PYTHONHOME");
        env["PYTHONPATH"] = Path.Combine(app, "packages");
        env["PYTHONNOUSERSITE"] = env["PYTHONDONTWRITEBYTECODE"] = "1";
        env["PYTHONUTF8"] = env["PYTHONSAFEPATH"] = "1";
        env["PYTHONIOENCODING"] = "utf-8";
        env["PATH"] = tools + Path.PathSeparator + env["PATH"];
        var server = new Process { StartInfo = info };
        server.ErrorDataReceived += (sender, e) => {
            if (!String.IsNullOrWhiteSpace(e.Data)) lastError = e.Data;
        };
        server.Start();
        server.BeginErrorReadLine();
        return server;
    }

    private async void Start(object sender, EventArgs e)
    {
        try {
            Directory.CreateDirectory(data);
            child = Launch();
            var ready = child.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(ready, Task.Delay(60000)) != ready)
                throw new TimeoutException("本机服务启动超时，请关闭后重试。");
            var line = await ready;
            if (closing) return;
            var hello = Regex.Match(line ?? "", @"\A(READY|REUSE) (http://127\.0\.0\.1:([1-9][0-9]{0,4})/)\z");
            if (!hello.Success || int.Parse(hello.Groups[3].Value) > 65535)
                throw new InvalidOperationException(lastError ?? "未收到本机工作台地址，请检查解压后的文件。");
            address = hello.Groups[2].Value;
            serviceRunning = true;
            bool reuse = hello.Groups[1].Value == "REUSE";
            if (reuse) Text = "openDEO  ·  已连接现有工作台";
            _ = WatchService(reuse);
            try { await ShowEditor(); }
            catch (Exception) { UseBrowser(); }
        } catch (Exception ex) {
            if (!closing) ShowStatus("无法启动 openDEO\r\n\r\n" + ex.Message);
        }
    }

    private async Task WatchService(bool reuse)
    {
        try {
            while (await child.StandardOutput.ReadLineAsync() != null) { }
        } catch (IOException) { }
        if (closing || reuse || IsDisposed) return;
        serviceRunning = false;
        ShowStatus("本机工作台已停止。请重新打开 openDEO。\r\n\r\n" + lastError);
    }

    private bool Local(string value)
    {
        // The handshake supplied a numeric IPv4 address and port, ending with "/".
        return value != null && value.StartsWith(address, StringComparison.Ordinal);
    }

    private async Task ShowEditor()
    {
        var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView2"));
        if (!CanShowEditor) return;
        var view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
        Controls.Add(view);
        view.BringToFront();
        await view.EnsureCoreWebView2Async(environment);
        if (!CanShowEditor) return;
        var core = view.CoreWebView2;
        core.Settings.AreHostObjectsAllowed = false;
        core.Settings.AreDevToolsEnabled = false;
        core.Settings.IsWebMessageEnabled = false;
        core.NavigationStarting += (sender, e) => e.Cancel = !Local(e.Uri);
        core.FrameNavigationStarting += (sender, e) => e.Cancel = !Local(e.Uri) && e.Uri != "about:blank";
        core.NewWindowRequested += (sender, e) => {
            e.Handled = true;
            if (Local(e.Uri)) Open(e.Uri);
        };
        // Keep the standard download UI. In-page JSON exports use a blob URL.
        core.DownloadStarting += (sender, e) => {
            var transfer = e.DownloadOperation;
            if (!Local(transfer.Uri) && !transfer.Uri.StartsWith("blob:" + address, StringComparison.Ordinal)) {
                e.Cancel = true;
                return;
            }
            if (transfer.State != CoreWebView2DownloadState.InProgress) return;
            transfers.Add(transfer);
            transfer.StateChanged += (source, args) => {
                if (transfer.State == CoreWebView2DownloadState.InProgress) transfers.Add(transfer);
                else transfers.Remove(transfer);
            };
        };
        bool loaded = false;
        core.NavigationCompleted += (sender, e) => {
            if (e.IsSuccess) loaded = true;
            else if (!loaded && e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled) UseBrowser();
        };
        core.ProcessFailed += (sender, e) => {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) {
                transfers.Clear();
                UseBrowser();
            }
        };
        // Restrict the desktop styling to the editor's own top-level document.
        var script = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "openDEOData", "desktop.js");
        await core.AddScriptToExecuteOnDocumentCreatedAsync(
            "if (window === window.top && location.origin + '/' === '" + address + "') {\n" +
            File.ReadAllText(script, Encoding.UTF8) + "\n}");
        if (!CanShowEditor) return;
        // Native file pickers, drag-and-drop and Downloads remain WebView2 defaults.
        message.Visible = false;
        core.Navigate(address);
    }

    private void UseBrowser()
    {
        if (!CanShowEditor) return;
        fallback = true;
        ShowStatus("桌面视图暂不可用，已切换到网页版。\r\n请保留本窗口，让工作台继续运行。\r\n\r\n" +
                   address + "\r\n\r\n安装或更新 Microsoft Edge WebView2 Runtime 后可重试桌面视图。");
        Open(address);
    }

    private async void Stop(object sender, FormClosingEventArgs e)
    {
        if (!closing && transfers.Count > 0 && e.CloseReason == CloseReason.UserClosing) {
            e.Cancel = true;
            MessageBox.Show(this, "正在保存文件，请等下载完成后再退出。", "openDEO");
            return;
        }
        if (child == null || child.HasExited) return;
        e.Cancel = true;
        if (closing) return;
        closing = true;
        ShowStatus("正在关闭工作台，等待当前剪辑任务完成…");
        // EOF ends only the server we started. A REUSE process never owns that server.
        try { child.StandardInput.Close(); }
        catch (IOException) { }
        await Task.Run(() => child.WaitForExit());
        Close();
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        closing = true;
        child?.Dispose();
        base.OnFormClosed(e);
    }
}
