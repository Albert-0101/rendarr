using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RendarrDesktop
{
    internal sealed class QueueItemInfo
    {
        public int Id;
        public string Title;
        public string Status;
        public double Progress;
        public long DownloadSpeed;
        public int? EtaSeconds;
    }

    internal static class NativeMethods
    {
        public const int WM_SETICON = 0x0080;
        public const int ICON_SMALL = 0;
        public const int ICON_BIG = 1;
        public const uint GW_OWNER = 4;
        public const int SW_RESTORE = 9;

        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern int SetCurrentProcessExplicitAppUserModelID(string AppID);

        [DllImport("shell32.dll", SetLastError = true)]
        public static extern int SHGetPropertyStoreForWindow(
            IntPtr hwnd,
            ref Guid iid,
            [MarshalAs(UnmanagedType.Interface)] out IPropertyStore propertyStore
        );

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        public static extern IntPtr SendMessage(IntPtr hWnd, int Msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out int lpdwProcessId);

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("ole32.dll")]
        public static extern int PropVariantClear(ref PropVariant pvar);

        [ComImport]
        [Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")]
        [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IPropertyStore
        {
            int GetCount(out uint cProps);
            int GetAt(uint iProp, out PropertyKey pkey);
            int GetValue(ref PropertyKey key, out PropVariant pv);
            int SetValue(ref PropertyKey key, ref PropVariant pv);
            int Commit();
        }

        [StructLayout(LayoutKind.Sequential, Pack = 4)]
        public struct PropertyKey
        {
            public Guid fmtid;
            public uint pid;

            public PropertyKey(Guid formatId, uint propId)
            {
                fmtid = formatId;
                pid = propId;
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct PropVariant
        {
            public ushort vt;
            public ushort wReserved1;
            public ushort wReserved2;
            public ushort wReserved3;
            public IntPtr pointerValue;
            public IntPtr pointerValue2;

            public static PropVariant FromString(string value)
            {
                PropVariant pv = new PropVariant();
                pv.vt = 31; // VT_LPWSTR
                pv.pointerValue = Marshal.StringToCoTaskMemUni(value);
                return pv;
            }
        }
    }

    internal static class Program
    {
        private const string AppUserModelId = "Rendarr.Desktop";
        private static Process _serverProcess;
        private static Icon _trayIcon;
        private static Icon _smallIcon;
        private static Icon _largeIcon;
        private static string _appVersion = "0.3.1";

        [STAThread]
        private static void Main(string[] args)
        {
            try
            {
                NativeMethods.SetCurrentProcessExplicitAppUserModelID(AppUserModelId);
            }
            catch { }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            _appVersion = ReadAppVersion(baseDir);
            _trayIcon = LoadAppIcon(SystemInformation.SmallIconSize);
            _smallIcon = LoadAppIcon(new Size(16, 16));
            _largeIcon = LoadAppIcon(new Size(48, 48));

            bool startMinimized = Array.Exists(
                args,
                delegate(string a)
                {
                    return string.Equals(a, "--minimized", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(a, "--tray", StringComparison.OrdinalIgnoreCase);
                }
            );

            bool createdNew;
            using (var mutex = new Mutex(true, "Local\\RendarrDesktopApp", out createdNew))
            {
                bool isPortable = Array.Exists(
                    args,
                    delegate(string a) { return string.Equals(a, "--portable", StringComparison.OrdinalIgnoreCase); }
                )
                    || File.Exists(Path.Combine(baseDir, "portable.txt"))
                    || Directory.Exists(Path.Combine(baseDir, "data"));

                string localData = isPortable
                    ? baseDir
                    : Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "Rendarr"
                    );
                Directory.CreateDirectory(localData);
                string urlFile = Path.Combine(localData, "app.url");

                if (!createdNew)
                {
                    if (File.Exists(urlFile))
                    {
                        string existingUrl = File.ReadAllText(urlFile).Trim();
                        if (!string.IsNullOrEmpty(existingUrl))
                        {
                            if (!FocusExistingAppWindow())
                            {
                                Process proc = LaunchBrowserAppWindow(existingUrl, localData);
                                ApplyTaskbarIconWithRetries(proc, 4000);
                            }
                        }
                    }
                    return;
                }

                string pythonExe = ResolvePythonExecutable(baseDir);
                if (pythonExe == null)
                {
                    MessageBox.Show(
                        "Python runtime was not found. Please reinstall Rendarr or install Python 3.11+.",
                        "Rendarr",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return;
                }

                int port = FindAvailablePort(7979);
                string appUrl = string.Format("http://127.0.0.1:{0}", port);
                File.WriteAllText(urlFile, appUrl);

                string dataDir = Path.Combine(localData, "data");
                Directory.CreateDirectory(dataDir);

                StartBackendServer(baseDir, pythonExe, port, dataDir);

                bool ready = WaitForServerWithSplash(appUrl + "/health", 30000);
                if (!ready)
                {
                    StopBackendServer();
                    MessageBox.Show(
                        "Rendarr server failed to start in time.",
                        "Rendarr",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return;
                }

                SessionEndingEventHandler sessionHandler = delegate { StopBackendServer(); };
                SystemEvents.SessionEnding += sessionHandler;

                try
                {
                    RunTrayHost(appUrl, localData, dataDir, startMinimized);
                }
                finally
                {
                    SystemEvents.SessionEnding -= sessionHandler;
                    StopBackendServer();
                }
            }
        }

        private static string ReadAppVersion(string baseDir)
        {
            try
            {
                string pyproject = Path.Combine(baseDir, "pyproject.toml");
                if (File.Exists(pyproject))
                {
                    string text = File.ReadAllText(pyproject);
                    Match m = Regex.Match(text, @"^\s*version\s*=\s*""([^""]+)""", RegexOptions.Multiline);
                    if (m.Success && !string.IsNullOrWhiteSpace(m.Groups[1].Value))
                    {
                        return m.Groups[1].Value.Trim();
                    }
                }
            }
            catch { }
            try
            {
                object[] attrs = Assembly.GetExecutingAssembly()
                    .GetCustomAttributes(typeof(AssemblyInformationalVersionAttribute), false);
                if (attrs != null && attrs.Length > 0)
                {
                    string infoVer = ((AssemblyInformationalVersionAttribute)attrs[0]).InformationalVersion;
                    if (!string.IsNullOrWhiteSpace(infoVer))
                    {
                        return infoVer.Trim();
                    }
                }
            }
            catch { }
            return "0.3.1";
        }

        private static string ResolvePythonExecutable(string baseDir)
        {
            string[] candidates = new string[]
            {
                Path.Combine(baseDir, ".venv\\Scripts\\pythonw.exe"),
                Path.Combine(baseDir, ".venv\\Scripts\\python.exe"),
                Path.Combine(baseDir, "python\\pythonw.exe"),
                Path.Combine(baseDir, "python\\python.exe"),
                @"C:\Program Files\Python314\pythonw.exe",
                @"C:\Program Files\Python314\python.exe",
                @"C:\Program Files\Python313\pythonw.exe",
                @"C:\Program Files\Python312\pythonw.exe",
                @"C:\Program Files\Python311\pythonw.exe"
            };

            foreach (string path in candidates)
            {
                if (File.Exists(path))
                {
                    return path;
                }
            }

            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string dir in pathEnv.Split(';'))
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                try
                {
                    string pw = Path.Combine(dir.Trim(), "pythonw.exe");
                    if (File.Exists(pw)) return pw;
                    string py = Path.Combine(dir.Trim(), "python.exe");
                    if (File.Exists(py)) return py;
                }
                catch { }
            }
            return null;
        }

        private static int FindAvailablePort(int preferredPort)
        {
            try
            {
                TcpListener probe = new TcpListener(IPAddress.Loopback, preferredPort);
                probe.Start();
                probe.Stop();
                return preferredPort;
            }
            catch
            {
                TcpListener ephemeral = new TcpListener(IPAddress.Loopback, 0);
                ephemeral.Start();
                int port = ((IPEndPoint)ephemeral.LocalEndpoint).Port;
                ephemeral.Stop();
                return port;
            }
        }

        private static void StartBackendServer(string baseDir, string pythonExe, int port, string dataDir)
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = pythonExe;
            psi.Arguments = string.Format("-m rendarr --host 127.0.0.1 --port {0}", port);
            psi.WorkingDirectory = baseDir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WindowStyle = ProcessWindowStyle.Hidden;

            string srcDir = Path.Combine(baseDir, "src");
            string sitePkgs = Path.Combine(baseDir, ".venv\\Lib\\site-packages");
            string existingPyPath = Environment.GetEnvironmentVariable("PYTHONPATH") ?? "";
            psi.EnvironmentVariables["PYTHONPATH"] = srcDir + ";" + sitePkgs + ";" + existingPyPath;
            psi.EnvironmentVariables["RENDARR_DATA_DIR"] = dataDir;

            _serverProcess = Process.Start(psi);
        }

        private static void StopBackendServer()
        {
            try
            {
                if (_serverProcess != null && !_serverProcess.HasExited)
                {
                    _serverProcess.Kill();
                    _serverProcess.WaitForExit(3000);
                }
            }
            catch { }
        }

        private static bool WaitForServerWithSplash(string healthUrl, int timeoutMs)
        {
            Form splash = new Form();
            splash.Text = "Rendarr";
            splash.Icon = _largeIcon;
            splash.FormBorderStyle = FormBorderStyle.FixedDialog;
            splash.StartPosition = FormStartPosition.CenterScreen;
            splash.ControlBox = false;
            splash.Size = new Size(340, 120);
            splash.BackColor = Color.FromArgb(22, 27, 36);
            splash.ForeColor = Color.White;

            Label lbl = new Label();
            lbl.Text = "Starting Rendarr Desktop...";
            lbl.Font = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            lbl.AutoSize = false;
            lbl.TextAlign = ContentAlignment.MiddleCenter;
            lbl.Dock = DockStyle.Fill;
            splash.Controls.Add(lbl);
            splash.Show();
            Application.DoEvents();

            bool ok = false;
            Stopwatch sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                Application.DoEvents();
                if (_serverProcess != null && _serverProcess.HasExited)
                {
                    break;
                }
                try
                {
                    HttpWebRequest req = (HttpWebRequest)WebRequest.Create(healthUrl);
                    req.Timeout = 800;
                    using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                    {
                        if (resp.StatusCode == HttpStatusCode.OK)
                        {
                            ok = true;
                            break;
                        }
                    }
                }
                catch
                {
                    Thread.Sleep(200);
                }
            }

            splash.Close();
            splash.Dispose();
            return ok;
        }

        private static Process LaunchBrowserAppWindow(string url, string localData)
        {
            string appRuntime = FindAppWindowRuntime();
            if (appRuntime == null) return null;

            string profileDir = Path.Combine(localData, "webview");
            Directory.CreateDirectory(profileDir);

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = appRuntime;
            psi.Arguments = string.Format(
                "--app=\"{0}\" --user-data-dir=\"{1}\" --window-size=1320,860 --no-first-run --no-default-browser-check",
                url,
                profileDir
            );
            psi.UseShellExecute = false;
            return Process.Start(psi);
        }

        private static void RunTrayHost(string appUrl, string localData, string dataDir, bool startMinimized)
        {
            bool exiting = false;
            bool shownTrayNotice = false;
            int pollInFlight = 0;
            List<QueueItemInfo> cachedQueue = new List<QueueItemInfo>();
            object queueLock = new object();
            Form fallbackForm = null;
            string appRuntime = FindAppWindowRuntime();

            using (var context = new ApplicationContext())
            using (var menu = new ContextMenuStrip())
            using (var tray = new NotifyIcon())
            using (var pollTimer = new System.Windows.Forms.Timer())
            {
                tray.Icon = _trayIcon;
                tray.Text = TruncateTrayText("Rendarr — Running");
                tray.Visible = true;
                tray.ContextMenuStrip = menu;

                Action<string> openAppPage = delegate(string pathSuffix)
                {
                    string targetUrl = string.IsNullOrEmpty(pathSuffix)
                        ? appUrl
                        : appUrl.TrimEnd('/') + "/" + pathSuffix.TrimStart('/');

                    if (appRuntime != null)
                    {
                        if (string.IsNullOrEmpty(pathSuffix) && FocusExistingAppWindow())
                        {
                            return;
                        }

                        Process winProc = LaunchBrowserAppWindow(targetUrl, localData);
                        ThreadPool.QueueUserWorkItem(delegate
                        {
                            ApplyTaskbarIconWithRetries(winProc, 5000);
                            if (winProc != null)
                            {
                                try
                                {
                                    if (!winProc.WaitForExit(1500))
                                    {
                                        winProc.WaitForExit();
                                        if (!exiting && !shownTrayNotice)
                                        {
                                            shownTrayNotice = true;
                                            int activeCount = 0;
                                            lock (queueLock)
                                            {
                                                foreach (QueueItemInfo q in cachedQueue)
                                                {
                                                    if (IsActiveStatus(q.Status)) activeCount++;
                                                }
                                            }
                                            string msg = activeCount > 0
                                                ? string.Format(
                                                    "Rendarr is still running in the system tray ({0} active download{1}).",
                                                    activeCount,
                                                    activeCount == 1 ? "" : "s"
                                                )
                                                : "Rendarr is still running in the system tray to continue background tasks and downloads.";
                                            try
                                            {
                                                tray.ShowBalloonTip(3500, "Rendarr Desktop", msg, ToolTipIcon.Info);
                                            }
                                            catch { }
                                        }
                                    }
                                }
                                catch { }
                            }
                        });
                    }
                    else
                    {
                        if (fallbackForm == null || fallbackForm.IsDisposed)
                        {
                            fallbackForm = CreateFallbackWindow(targetUrl, delegate { return exiting; }, delegate
                            {
                                if (!exiting && !shownTrayNotice)
                                {
                                    shownTrayNotice = true;
                                    try
                                    {
                                        tray.ShowBalloonTip(
                                            3500,
                                            "Rendarr Desktop",
                                            "Rendarr is minimized to the system tray to continue downloads.",
                                            ToolTipIcon.Info
                                        );
                                    }
                                    catch { }
                                }
                            });
                        }
                        else
                        {
                            foreach (Control ctrl in fallbackForm.Controls)
                            {
                                WebBrowser wb = ctrl as WebBrowser;
                                if (wb != null)
                                {
                                    wb.Navigate(targetUrl);
                                    break;
                                }
                            }
                        }
                        fallbackForm.Show();
                        if (fallbackForm.WindowState == FormWindowState.Minimized)
                        {
                            fallbackForm.WindowState = FormWindowState.Normal;
                        }
                        fallbackForm.Activate();
                    }
                };

                Action refreshQueueAsync = delegate
                {
                    if (Interlocked.CompareExchange(ref pollInFlight, 1, 0) != 0)
                    {
                        return;
                    }
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        try
                        {
                            List<QueueItemInfo> items = FetchQueueItems(appUrl);
                            if (items != null)
                            {
                                lock (queueLock)
                                {
                                    cachedQueue = items;
                                }
                                string tooltip = BuildTrayTooltip(items);
                                try
                                {
                                    if (tray.Visible)
                                    {
                                        tray.Text = tooltip;
                                    }
                                }
                                catch { }
                            }
                            ApplyTaskbarIconToOpenAppWindows();
                        }
                        catch { }
                        finally
                        {
                            Interlocked.Exchange(ref pollInFlight, 0);
                        }
                    });
                };

                Action<string> postApiAsync = delegate(string endpoint)
                {
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        try
                        {
                            PostApiAction(appUrl + endpoint);
                        }
                        catch { }
                        refreshQueueAsync();
                    });
                };

                Action rebuildContextMenu = delegate
                {
                    menu.Items.Clear();

                    ToolStripMenuItem openItem = new ToolStripMenuItem("Open Rendarr");
                    openItem.Font = new Font(openItem.Font, FontStyle.Bold);
                    openItem.Click += delegate { openAppPage(""); };
                    menu.Items.Add(openItem);

                    ToolStripMenuItem browserItem = new ToolStripMenuItem("Open in Default Browser");
                    browserItem.Click += delegate
                    {
                        try { Process.Start(appUrl); } catch { }
                    };
                    menu.Items.Add(browserItem);

                    menu.Items.Add(new ToolStripSeparator());

                    List<QueueItemInfo> snapshot;
                    lock (queueLock)
                    {
                        snapshot = new List<QueueItemInfo>(cachedQueue);
                    }

                    List<QueueItemInfo> activeItems = new List<QueueItemInfo>();
                    int downloadingCount = 0;
                    foreach (QueueItemInfo item in snapshot)
                    {
                        if (IsActiveStatus(item.Status))
                        {
                            activeItems.Add(item);
                            if (string.Equals(item.Status, "downloading", StringComparison.OrdinalIgnoreCase))
                            {
                                downloadingCount++;
                            }
                        }
                    }

                    if (activeItems.Count == 0)
                    {
                        ToolStripMenuItem noneItem = new ToolStripMenuItem("Active Downloads: None");
                        noneItem.Enabled = false;
                        menu.Items.Add(noneItem);
                    }
                    else
                    {
                        ToolStripMenuItem headerItem = new ToolStripMenuItem(
                            string.Format("Active Downloads ({0} active, {1} downloading)", activeItems.Count, downloadingCount)
                        );
                        headerItem.Enabled = false;
                        menu.Items.Add(headerItem);

                        int limit = Math.Min(activeItems.Count, 6);
                        for (int i = 0; i < limit; i++)
                        {
                            QueueItemInfo dl = activeItems[i];
                            ToolStripMenuItem dlItem = new ToolStripMenuItem(FormatDownloadMenuLine(dl));

                            bool isPaused = string.Equals(dl.Status, "paused", StringComparison.OrdinalIgnoreCase);
                            int dlId = dl.Id;
                            ToolStripMenuItem toggleItem = new ToolStripMenuItem(isPaused ? "Resume Download" : "Pause Download");
                            toggleItem.Click += delegate
                            {
                                postApiAsync(string.Format("/api/queue/{0}/{1}", dlId, isPaused ? "resume" : "pause"));
                            };
                            dlItem.DropDownItems.Add(toggleItem);

                            ToolStripMenuItem viewDlItem = new ToolStripMenuItem("View in Downloads");
                            viewDlItem.Click += delegate { openAppPage("/downloads"); };
                            dlItem.DropDownItems.Add(viewDlItem);

                            menu.Items.Add(dlItem);
                        }

                        if (activeItems.Count > limit)
                        {
                            ToolStripMenuItem moreItem = new ToolStripMenuItem(
                                string.Format("... and {0} more in queue", activeItems.Count - limit)
                            );
                            moreItem.Click += delegate { openAppPage("/downloads"); };
                            menu.Items.Add(moreItem);
                        }
                    }

                    menu.Items.Add(new ToolStripSeparator());

                    ToolStripMenuItem downloadsNav = new ToolStripMenuItem("Downloads");
                    downloadsNav.Click += delegate { openAppPage("/downloads"); };
                    menu.Items.Add(downloadsNav);

                    ToolStripMenuItem libraryNav = new ToolStripMenuItem("Library");
                    libraryNav.Click += delegate { openAppPage("/library"); };
                    menu.Items.Add(libraryNav);

                    ToolStripMenuItem discoverNav = new ToolStripMenuItem("Discover");
                    discoverNav.Click += delegate { openAppPage("/discover"); };
                    menu.Items.Add(discoverNav);

                    ToolStripMenuItem settingsNav = new ToolStripMenuItem("Settings");
                    settingsNav.Click += delegate { openAppPage("/settings"); };
                    menu.Items.Add(settingsNav);

                    menu.Items.Add(new ToolStripSeparator());

                    ToolStripMenuItem syncItem = new ToolStripMenuItem("Sync Downloads Now");
                    syncItem.Click += delegate { postApiAsync("/api/queue/sync"); };
                    menu.Items.Add(syncItem);

                    ToolStripMenuItem dataFolderItem = new ToolStripMenuItem("Open Data Folder");
                    dataFolderItem.Click += delegate
                    {
                        try { Process.Start("explorer.exe", dataDir); } catch { }
                    };
                    menu.Items.Add(dataFolderItem);

                    menu.Items.Add(new ToolStripSeparator());

                    ToolStripMenuItem versionItem = new ToolStripMenuItem("Rendarr v" + _appVersion);
                    versionItem.Enabled = false;
                    menu.Items.Add(versionItem);

                    ToolStripMenuItem exitItem = new ToolStripMenuItem("Exit Rendarr");
                    exitItem.Click += delegate
                    {
                        exiting = true;
                        pollTimer.Stop();
                        if (fallbackForm != null && !fallbackForm.IsDisposed)
                        {
                            try { fallbackForm.Close(); } catch { }
                        }
                        tray.Visible = false;
                        context.ExitThread();
                    };
                    menu.Items.Add(exitItem);
                };

                menu.Opening += delegate
                {
                    rebuildContextMenu();
                    refreshQueueAsync();
                };

                tray.DoubleClick += delegate { openAppPage(""); };

                pollTimer.Interval = 3000;
                pollTimer.Tick += delegate { refreshQueueAsync(); };
                pollTimer.Start();

                rebuildContextMenu();
                refreshQueueAsync();

                if (!startMinimized)
                {
                    openAppPage("");
                }

                Application.Run(context);
                pollTimer.Stop();
                tray.Visible = false;
            }
        }

        private static Form CreateFallbackWindow(string appUrl, Func<bool> isExiting, Action onHiddenToTray)
        {
            Form host = new Form();
            host.Text = "Rendarr";
            host.Icon = _largeIcon;
            host.Size = new Size(1280, 820);
            host.StartPosition = FormStartPosition.CenterScreen;

            WebBrowser wb = new WebBrowser();
            wb.Dock = DockStyle.Fill;
            wb.ScriptErrorsSuppressed = true;
            wb.Navigate(appUrl);
            host.Controls.Add(wb);

            host.FormClosing += delegate(object sender, FormClosingEventArgs e)
            {
                if (e.CloseReason == CloseReason.UserClosing && !isExiting())
                {
                    e.Cancel = true;
                    host.Hide();
                    if (onHiddenToTray != null)
                    {
                        onHiddenToTray();
                    }
                }
            };
            return host;
        }

        private static List<QueueItemInfo> FetchQueueItems(string appUrl)
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(appUrl.TrimEnd('/') + "/api/queue");
            req.Method = "GET";
            req.Timeout = 2000;
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
            using (Stream stream = resp.GetResponseStream())
            using (StreamReader reader = new StreamReader(stream, Encoding.UTF8))
            {
                string json = reader.ReadToEnd();
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                ArrayList rawList = serializer.DeserializeObject(json) as ArrayList;
                List<QueueItemInfo> items = new List<QueueItemInfo>();
                if (rawList == null) return items;

                foreach (object obj in rawList)
                {
                    Dictionary<string, object> dict = obj as Dictionary<string, object>;
                    if (dict == null) continue;

                    QueueItemInfo info = new QueueItemInfo();
                    info.Id = ToInt(dict, "id");
                    info.Title = ToStringVal(dict, "title");
                    info.Status = ToStringVal(dict, "status");
                    info.Progress = ToDouble(dict, "progress");
                    info.DownloadSpeed = ToLong(dict, "download_speed");
                    info.EtaSeconds = ToNullableInt(dict, "eta_seconds");
                    items.Add(info);
                }
                return items;
            }
        }

        private static void PostApiAction(string url)
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "POST";
            req.ContentLength = 0;
            req.Timeout = 3000;
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse()) { }
        }

        private static bool IsActiveStatus(string status)
        {
            if (string.IsNullOrEmpty(status)) return false;
            return string.Equals(status, "downloading", StringComparison.OrdinalIgnoreCase)
                || string.Equals(status, "queued", StringComparison.OrdinalIgnoreCase)
                || string.Equals(status, "paused", StringComparison.OrdinalIgnoreCase);
        }

        private static string BuildTrayTooltip(List<QueueItemInfo> items)
        {
            int active = 0;
            int downloading = 0;
            double progressSum = 0;
            foreach (QueueItemInfo item in items)
            {
                if (!IsActiveStatus(item.Status)) continue;
                active++;
                if (string.Equals(item.Status, "downloading", StringComparison.OrdinalIgnoreCase))
                {
                    downloading++;
                    progressSum += Math.Max(0, Math.Min(100, item.Progress));
                }
            }

            if (downloading > 0)
            {
                int avg = (int)Math.Round(progressSum / downloading);
                return TruncateTrayText(
                    string.Format("Rendarr — {0} downloading ({1}%)", downloading, avg)
                );
            }
            if (active > 0)
            {
                return TruncateTrayText(
                    string.Format("Rendarr — {0} in queue", active)
                );
            }
            return "Rendarr — Idle (0 active downloads)";
        }

        private static string TruncateTrayText(string text)
        {
            if (string.IsNullOrEmpty(text)) return "Rendarr";
            return text.Length <= 63 ? text : text.Substring(0, 60) + "...";
        }

        private static string FormatDownloadMenuLine(QueueItemInfo item)
        {
            string title = string.IsNullOrWhiteSpace(item.Title) ? "Untitled" : item.Title.Trim();
            if (title.Length > 30)
            {
                title = title.Substring(0, 27) + "...";
            }

            double pct = Math.Max(0, Math.Min(100, item.Progress));
            string statusLower = (item.Status ?? "").ToLowerInvariant();
            if (statusLower == "paused")
            {
                return string.Format("[Paused {0:0}%] {1}", pct, title);
            }
            if (statusLower == "queued")
            {
                return string.Format("[Queued {0:0}%] {1}", pct, title);
            }

            string speedText = item.DownloadSpeed > 0 ? ", " + FormatSpeed(item.DownloadSpeed) : "";
            string etaText = item.EtaSeconds.HasValue && item.EtaSeconds.Value > 0
                ? ", " + FormatEta(item.EtaSeconds.Value)
                : "";
            return string.Format("[{0:0.0}%{1}{2}] {3}", pct, speedText, etaText, title);
        }

        private static string FormatSpeed(long bytesPerSec)
        {
            if (bytesPerSec >= 1024 * 1024)
            {
                return string.Format("{0:0.0} MB/s", bytesPerSec / (1024.0 * 1024.0));
            }
            if (bytesPerSec >= 1024)
            {
                return string.Format("{0:0} KB/s", bytesPerSec / 1024.0);
            }
            return string.Format("{0} B/s", bytesPerSec);
        }

        private static string FormatEta(int seconds)
        {
            if (seconds < 60) return seconds + "s";
            int mins = seconds / 60;
            if (mins < 60) return mins + "m";
            int hrs = mins / 60;
            int remMins = mins % 60;
            return string.Format("{0}h {1}m", hrs, remMins);
        }

        private static int ToInt(Dictionary<string, object> d, string key)
        {
            object val;
            if (!d.TryGetValue(key, out val) || val == null) return 0;
            try { return Convert.ToInt32(val); } catch { return 0; }
        }

        private static int? ToNullableInt(Dictionary<string, object> d, string key)
        {
            object val;
            if (!d.TryGetValue(key, out val) || val == null) return null;
            try { return Convert.ToInt32(val); } catch { return null; }
        }

        private static long ToLong(Dictionary<string, object> d, string key)
        {
            object val;
            if (!d.TryGetValue(key, out val) || val == null) return 0;
            try { return Convert.ToInt64(val); } catch { return 0; }
        }

        private static double ToDouble(Dictionary<string, object> d, string key)
        {
            object val;
            if (!d.TryGetValue(key, out val) || val == null) return 0;
            try { return Convert.ToDouble(val); } catch { return 0; }
        }

        private static string ToStringVal(Dictionary<string, object> d, string key)
        {
            object val;
            if (!d.TryGetValue(key, out val) || val == null) return "";
            return Convert.ToString(val) ?? "";
        }

        private static bool FocusExistingAppWindow()
        {
            IntPtr found = IntPtr.Zero;
            NativeMethods.EnumWindows(delegate(IntPtr hwnd, IntPtr lParam)
            {
                if (!IsRendarrBrowserAppWindow(hwnd)) return true;
                found = hwnd;
                return false;
            }, IntPtr.Zero);

            if (found != IntPtr.Zero)
            {
                try
                {
                    if (NativeMethods.IsIconic(found))
                    {
                        NativeMethods.ShowWindow(found, NativeMethods.SW_RESTORE);
                    }
                    NativeMethods.SetForegroundWindow(found);
                    ApplyWindowIdentity(found);
                    return true;
                }
                catch { }
            }
            return false;
        }

        private static void ApplyTaskbarIconWithRetries(Process proc, int totalMs)
        {
            Stopwatch sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < totalMs)
            {
                ApplyTaskbarIconToOpenAppWindows(proc != null ? proc.Id : 0);
                Thread.Sleep(350);
            }
        }

        private static void ApplyTaskbarIconToOpenAppWindows()
        {
            ApplyTaskbarIconToOpenAppWindows(0);
        }

        private static void ApplyTaskbarIconToOpenAppWindows(int preferredPid)
        {
            try
            {
                NativeMethods.EnumWindows(delegate(IntPtr hwnd, IntPtr lParam)
                {
                    if (IsRendarrBrowserAppWindow(hwnd, preferredPid))
                    {
                        ApplyWindowIdentity(hwnd);
                    }
                    return true;
                }, IntPtr.Zero);
            }
            catch { }
        }

        private static bool IsRendarrBrowserAppWindow(IntPtr hwnd)
        {
            return IsRendarrBrowserAppWindow(hwnd, 0);
        }

        private static bool IsRendarrBrowserAppWindow(IntPtr hwnd, int preferredPid)
        {
            try
            {
                if (!NativeMethods.IsWindowVisible(hwnd)) return false;
                if (NativeMethods.GetWindow(hwnd, NativeMethods.GW_OWNER) != IntPtr.Zero) return false;

                StringBuilder cls = new StringBuilder(128);
                NativeMethods.GetClassName(hwnd, cls, cls.Capacity);
                string className = cls.ToString();
                if (!string.Equals(className, "Chrome_WidgetWin_1", StringComparison.Ordinal)) return false;

                int pid;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid <= 0) return false;

                if (preferredPid > 0 && pid == preferredPid)
                {
                    return true;
                }

                StringBuilder titleBuf = new StringBuilder(512);
                NativeMethods.GetWindowText(hwnd, titleBuf, titleBuf.Capacity);
                string title = titleBuf.ToString().Trim();
                if (string.IsNullOrEmpty(title)) return false;

                bool matchesTitle = string.Equals(title, "Rendarr", StringComparison.OrdinalIgnoreCase)
                    || title.EndsWith("— Rendarr", StringComparison.OrdinalIgnoreCase)
                    || title.EndsWith("- Rendarr", StringComparison.OrdinalIgnoreCase);
                if (!matchesTitle) return false;

                Process proc = Process.GetProcessById(pid);
                string procName = (proc.ProcessName ?? "").ToLowerInvariant();
                return procName == "msedge" || procName == "chrome";
            }
            catch
            {
                return false;
            }
        }

        private static void ApplyWindowIdentity(IntPtr hwnd)
        {
            try
            {
                if (_smallIcon != null)
                {
                    NativeMethods.SendMessage(hwnd, NativeMethods.WM_SETICON, new IntPtr(NativeMethods.ICON_SMALL), _smallIcon.Handle);
                }
                if (_largeIcon != null)
                {
                    NativeMethods.SendMessage(hwnd, NativeMethods.WM_SETICON, new IntPtr(NativeMethods.ICON_BIG), _largeIcon.Handle);
                }
            }
            catch { }

            try
            {
                Guid iid = new Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99");
                NativeMethods.IPropertyStore store;
                if (NativeMethods.SHGetPropertyStoreForWindow(hwnd, ref iid, out store) == 0 && store != null)
                {
                    try
                    {
                        Guid aumidGuid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
                        string exePath = Application.ExecutablePath;
                        SetStringProperty(store, new NativeMethods.PropertyKey(aumidGuid, 5), AppUserModelId);
                        SetStringProperty(store, new NativeMethods.PropertyKey(aumidGuid, 2), "\"" + exePath + "\"");
                        SetStringProperty(store, new NativeMethods.PropertyKey(aumidGuid, 4), "Rendarr");
                        SetStringProperty(store, new NativeMethods.PropertyKey(aumidGuid, 3), exePath + ",0");
                        store.Commit();
                    }
                    finally
                    {
                        Marshal.ReleaseComObject(store);
                    }
                }
            }
            catch { }
        }

        private static void SetStringProperty(
            NativeMethods.IPropertyStore store,
            NativeMethods.PropertyKey key,
            string value
        )
        {
            NativeMethods.PropVariant pv = NativeMethods.PropVariant.FromString(value);
            try
            {
                store.SetValue(ref key, ref pv);
            }
            finally
            {
                NativeMethods.PropVariantClear(ref pv);
            }
        }

        private static string FindAppWindowRuntime()
        {
            string[] runtimes = new string[]
            {
                @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                @"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                @"C:\Program Files\Google\Chrome\Application\chrome.exe",
                @"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
            };
            foreach (string path in runtimes)
            {
                if (File.Exists(path))
                {
                    return path;
                }
            }
            return null;
        }

        private static Icon LoadAppIcon(Size targetSize)
        {
            try
            {
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream("rendarr.ico"))
                {
                    if (resStream != null)
                    {
                        return new Icon(resStream, targetSize);
                    }
                }
            }
            catch { }

            try
            {
                string icoPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "rendarr.ico");
                if (File.Exists(icoPath))
                {
                    return new Icon(icoPath, targetSize);
                }
            }
            catch { }

            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null) return exeIcon;
            }
            catch { }

            return SystemIcons.Application;
        }
    }
}
