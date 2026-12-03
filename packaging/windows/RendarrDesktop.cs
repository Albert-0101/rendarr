using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Windows.Forms;

namespace RendarrDesktop
{
    internal static class Program
    {
        private static Process _serverProcess;

        [STAThread]
        private static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool createdNew;
            using (var mutex = new Mutex(true, "Local\\RendarrDesktopApp", out createdNew))
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                bool isPortable = Array.Exists(args, a => string.Equals(a, "--portable", StringComparison.OrdinalIgnoreCase))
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
                            LaunchAppWindow(existingUrl, localData, false);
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

                try
                {
                    LaunchAppWindow(appUrl, localData, true);
                }
                finally
                {
                    StopBackendServer();
                }
            }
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
            splash.Icon = GetAppIcon();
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

        private static void LaunchAppWindow(string appUrl, string localData, bool waitForExit)
        {
            string appRuntime = FindAppWindowRuntime();
            if (appRuntime != null)
            {
                string profileDir = Path.Combine(localData, "webview");
                Directory.CreateDirectory(profileDir);

                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = appRuntime;
                psi.Arguments = string.Format(
                    "--app=\"{0}\" --user-data-dir=\"{1}\" --window-size=1320,860 --no-first-run --no-default-browser-check",
                    appUrl,
                    profileDir
                );
                psi.UseShellExecute = false;
                Process winProc = Process.Start(psi);
                if (waitForExit && winProc != null)
                {
                    // Edge/Chrome may hand off to an existing browser process and exit immediately.
                    // If it stays alive >2s, wait for window close; otherwise keep backend alive in tray.
                    if (!winProc.WaitForExit(2000))
                    {
                        winProc.WaitForExit();
                    }
                    else
                    {
                        RunTrayHost(appUrl, localData);
                    }
                }
                return;
            }

            // Embedded WinForms WebBrowser fallback if Edge/Chrome are unavailable
            Form host = new Form();
            host.Text = "Rendarr";
            host.Icon = GetAppIcon();
            host.Size = new Size(1280, 820);
            host.StartPosition = FormStartPosition.CenterScreen;
            WebBrowser wb = new WebBrowser();
            wb.Dock = DockStyle.Fill;
            wb.ScriptErrorsSuppressed = true;
            wb.Navigate(appUrl);
            host.Controls.Add(wb);
            Application.Run(host);
        }

        private static void RunTrayHost(string appUrl, string localData)
        {
            using (var context = new ApplicationContext())
            using (var menu = new ContextMenuStrip())
            using (var tray = new NotifyIcon())
            {
                tray.Icon = GetAppIcon();
                tray.Text = "Rendarr Desktop";
                tray.Visible = true;

                menu.Items.Add("Open Rendarr", null, delegate { LaunchAppWindow(appUrl, localData, false); });
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Exit Rendarr", null, delegate { context.ExitThread(); });

                tray.ContextMenuStrip = menu;
                tray.DoubleClick += delegate { LaunchAppWindow(appUrl, localData, false); };

                Application.Run(context);
                tray.Visible = false;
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

        private static Icon GetAppIcon()
        {
            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null) return exeIcon;
            }
            catch { }

            try
            {
                string icoPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "rendarr.ico");
                if (File.Exists(icoPath)) return new Icon(icoPath);
            }
            catch { }

            return SystemIcons.Application;
        }
    }
}
