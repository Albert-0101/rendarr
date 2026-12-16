using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RendarrInstaller
{
    internal static class Program
    {
        [DllImport("shell32.dll")]
        private static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool silent = false;
            bool uninstall = false;
            bool noLaunch = false;
            bool noShortcuts = false;
            string targetDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs\\Rendarr"
            );

            foreach (string arg in args)
            {
                if (arg.Equals("/S", StringComparison.OrdinalIgnoreCase) ||
                    arg.Equals("/silent", StringComparison.OrdinalIgnoreCase) ||
                    arg.Equals("--silent", StringComparison.OrdinalIgnoreCase))
                {
                    silent = true;
                }
                else if (arg.Equals("/uninstall", StringComparison.OrdinalIgnoreCase) ||
                         arg.Equals("--uninstall", StringComparison.OrdinalIgnoreCase))
                {
                    uninstall = true;
                }
                else if (arg.Equals("/nolaunch", StringComparison.OrdinalIgnoreCase) ||
                         arg.Equals("--nolaunch", StringComparison.OrdinalIgnoreCase))
                {
                    noLaunch = true;
                }
                else if (arg.Equals("/noshortcuts", StringComparison.OrdinalIgnoreCase) ||
                         arg.Equals("--noshortcuts", StringComparison.OrdinalIgnoreCase))
                {
                    noShortcuts = true;
                }
                else if (arg.StartsWith("/D=", StringComparison.OrdinalIgnoreCase))
                {
                    targetDir = arg.Substring(3).Trim('"');
                }
            }

            if (uninstall)
            {
                PerformUninstall(targetDir, silent);
                return 0;
            }

            if (silent)
            {
                try
                {
                    InstallPayload(targetDir, !noShortcuts, !noShortcuts, !noLaunch, null);
                    return 0;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine(ex.Message);
                    return 1;
                }
            }

            Application.Run(new InstallerForm(targetDir));
            return 0;
        }

        internal static void InstallPayload(
            string installDir,
            bool desktopShortcut,
            bool startMenuShortcut,
            bool launchAfter,
            Action<int, string> progressCallback
        )
        {
            if (progressCallback != null) progressCallback(10, "Preparing installation directory...");
            Directory.CreateDirectory(installDir);

            string tempZip = Path.Combine(Path.GetTempPath(), "rentarr-payload-" + Guid.NewGuid().ToString("N") + ".zip");
            try
            {
                if (progressCallback != null) progressCallback(25, "Extracting application package...");
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream("rentarr-payload.zip"))
                {
                    if (resStream == null)
                    {
                        throw new InvalidOperationException("Embedded payload rentarr-payload.zip was not found.");
                    }
                    using (FileStream fs = File.Create(tempZip))
                    {
                        resStream.CopyTo(fs);
                    }
                }

                if (progressCallback != null) progressCallback(45, "Installing Rendarr files...");
                using (ZipArchive archive = ZipFile.OpenRead(tempZip))
                {
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string destPath = Path.GetFullPath(Path.Combine(installDir, entry.FullName));
                        if (!destPath.StartsWith(Path.GetFullPath(installDir), StringComparison.OrdinalIgnoreCase))
                        {
                            continue;
                        }
                        if (string.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(destPath);
                        }
                        else
                        {
                            Directory.CreateDirectory(Path.GetDirectoryName(destPath));
                            entry.ExtractToFile(destPath, true);
                        }
                    }
                }

                if (progressCallback != null) progressCallback(85, "Creating shortcuts and uninstaller...");
                string exePath = Path.Combine(installDir, "Rendarr.exe");
                string icoPath = Path.Combine(installDir, "rendarr.ico");
                string iconLocation = File.Exists(icoPath) ? icoPath + ",0" : exePath + ",0";
                if (desktopShortcut)
                {
                    string desktopLnk = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                        "Rendarr.lnk"
                    );
                    CreateShortcut(desktopLnk, exePath, installDir, "Rendarr Media Automation Desktop", iconLocation);
                }
                if (startMenuShortcut)
                {
                    string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
                    string startMenuRootLnk = Path.Combine(programsDir, "Rendarr.lnk");
                    CreateShortcut(
                        startMenuRootLnk,
                        exePath,
                        installDir,
                        "Rendarr Media Automation Desktop",
                        iconLocation
                    );
                    string startMenuDir = Path.Combine(programsDir, "Rendarr");
                    if (Directory.Exists(startMenuDir))
                    {
                        try { Directory.Delete(startMenuDir, true); } catch { }
                    }
                }

                try { SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero); } catch { }

                WriteUninstallMetadata(installDir);
                if (progressCallback != null) progressCallback(100, "Installation complete!");

                if (launchAfter && File.Exists(exePath))
                {
                    ProcessStartInfo psi = new ProcessStartInfo();
                    psi.FileName = exePath;
                    psi.WorkingDirectory = installDir;
                    psi.UseShellExecute = true;
                    Process.Start(psi);
                }
            }
            finally
            {
                if (File.Exists(tempZip))
                {
                    try { File.Delete(tempZip); } catch { }
                }
            }
        }

        private static void CreateShortcut(string shortcutPath, string targetPath, string workingDir, string description, string iconLocation)
        {
            try
            {
                Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                if (shellType == null) return;
                object shell = Activator.CreateInstance(shellType);
                object shortcut = shellType.InvokeMember(
                    "CreateShortcut",
                    BindingFlags.InvokeMethod,
                    null,
                    shell,
                    new object[] { shortcutPath }
                );
                Type scType = shortcut.GetType();
                scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
                scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDir });
                scType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { description });
                if (!string.IsNullOrEmpty(iconLocation))
                {
                    scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { iconLocation });
                }
                scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
            }
            catch { }
        }

        private static string ReadInstalledVersion(string installDir)
        {
            try
            {
                string pyproject = Path.Combine(installDir, "pyproject.toml");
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
            return "0.2.16";
        }

        private static void WriteUninstallMetadata(string installDir)
        {
            string uninstallBat = Path.Combine(installDir, "Uninstall.bat");
            string desktopLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "Rendarr.lnk"
            );
            string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string startMenuLnk = Path.Combine(programsDir, "Rendarr.lnk");
            string startMenuDir = Path.Combine(programsDir, "Rendarr");

            string batContent = string.Join("\r\n", new string[]
            {
                "@echo off",
                "taskkill /F /IM Rendarr.exe >nul 2>&1",
                string.Format("if exist \"{0}\" del /Q \"{0}\"", desktopLnk),
                string.Format("if exist \"{0}\" del /Q \"{0}\"", startMenuLnk),
                string.Format("if exist \"{0}\" rmdir /S /Q \"{0}\"", startMenuDir),
                "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Rendarr\" /f >nul 2>&1",
                string.Format("start \"\" /B cmd /c \"ping 127.0.0.1 -n 2 >nul & rmdir /S /Q \"\"{0}\"\"\"", installDir)
            });
            File.WriteAllText(uninstallBat, batContent);

            string installedVersion = ReadInstalledVersion(installDir);
            string exePath = Path.Combine(installDir, "Rendarr.exe");
            string icoPath = Path.Combine(installDir, "rendarr.ico");
            string displayIcon = File.Exists(icoPath) ? icoPath + ",0" : exePath + ",0";

            try
            {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Rendarr"
                ))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayName", "Rendarr");
                        key.SetValue("DisplayVersion", installedVersion);
                        key.SetValue("Publisher", "Rendarr");
                        key.SetValue("DisplayIcon", displayIcon);
                        key.SetValue("InstallLocation", installDir);
                        key.SetValue("UninstallString", "\"" + uninstallBat + "\"");
                        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                    }
                }
            }
            catch { }
        }

        private static void PerformUninstall(string installDir, bool silent)
        {
            string desktopLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "Rendarr.lnk"
            );
            string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string startMenuLnk = Path.Combine(programsDir, "Rendarr.lnk");
            string startMenuDir = Path.Combine(programsDir, "Rendarr");
            try { if (File.Exists(desktopLnk)) File.Delete(desktopLnk); } catch { }
            try { if (File.Exists(startMenuLnk)) File.Delete(startMenuLnk); } catch { }
            try { if (Directory.Exists(startMenuDir)) Directory.Delete(startMenuDir, true); } catch { }
            try { SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero); } catch { }
            try { Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\Rendarr", false); } catch { }
            try { if (Directory.Exists(installDir)) Directory.Delete(installDir, true); } catch { }
            if (!silent)
            {
                MessageBox.Show("Rendarr has been uninstalled.", "Rendarr Setup", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
        }
    }

    internal sealed class InstallerForm : Form
    {
        private readonly TextBox _dirBox;
        private readonly CheckBox _chkDesktop;
        private readonly CheckBox _chkStartMenu;
        private readonly CheckBox _chkLaunch;
        private readonly ProgressBar _progress;
        private readonly Label _statusLabel;
        private readonly Button _installBtn;
        private readonly Button _cancelBtn;

        public InstallerForm(string defaultDir)
        {
            Icon appIcon = null;
            try { appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            Text = "Rendarr Setup";
            if (appIcon != null) Icon = appIcon;
            Size = new Size(520, 360);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(20, 24, 33);
            ForeColor = Color.White;

            PictureBox logoBox = new PictureBox();
            logoBox.Location = new Point(22, 18);
            logoBox.Size = new Size(44, 44);
            logoBox.SizeMode = PictureBoxSizeMode.Zoom;
            if (appIcon != null)
            {
                logoBox.Image = appIcon.ToBitmap();
            }

            Label title = new Label();
            title.Text = "Install Rendarr Desktop";
            title.Font = new Font("Segoe UI", 14f, FontStyle.Bold);
            title.Location = new Point(76, 16);
            title.AutoSize = true;

            Label sub = new Label();
            sub.Text = "Unified *arr desktop app with IMDb metadata, built-in torrent engine, and indexers.";
            sub.ForeColor = Color.FromArgb(175, 184, 200);
            sub.Location = new Point(76, 44);
            sub.Size = new Size(406, 30);

            Label dirLbl = new Label();
            dirLbl.Text = "Installation Folder:";
            dirLbl.Location = new Point(22, 84);
            dirLbl.AutoSize = true;

            _dirBox = new TextBox();
            _dirBox.Text = defaultDir;
            _dirBox.Location = new Point(22, 106);
            _dirBox.Size = new Size(375, 24);
            _dirBox.BackColor = Color.FromArgb(14, 17, 24);
            _dirBox.ForeColor = Color.White;

            Button browseBtn = new Button();
            browseBtn.Text = "Browse...";
            browseBtn.Location = new Point(405, 105);
            browseBtn.Size = new Size(78, 25);
            browseBtn.FlatStyle = FlatStyle.Flat;
            browseBtn.Click += delegate
            {
                using (FolderBrowserDialog fbd = new FolderBrowserDialog())
                {
                    fbd.SelectedPath = _dirBox.Text;
                    if (fbd.ShowDialog() == DialogResult.OK)
                    {
                        _dirBox.Text = fbd.SelectedPath;
                    }
                }
            };

            _chkDesktop = new CheckBox();
            _chkDesktop.Text = "Create Desktop shortcut";
            _chkDesktop.Checked = true;
            _chkDesktop.Location = new Point(22, 144);
            _chkDesktop.AutoSize = true;

            _chkStartMenu = new CheckBox();
            _chkStartMenu.Text = "Create Start Menu shortcut";
            _chkStartMenu.Checked = true;
            _chkStartMenu.Location = new Point(22, 170);
            _chkStartMenu.AutoSize = true;

            _chkLaunch = new CheckBox();
            _chkLaunch.Text = "Run Rendarr Desktop immediately after installation";
            _chkLaunch.Checked = true;
            _chkLaunch.Location = new Point(22, 196);
            _chkLaunch.AutoSize = true;

            _statusLabel = new Label();
            _statusLabel.Text = "Ready to install.";
            _statusLabel.ForeColor = Color.FromArgb(175, 184, 200);
            _statusLabel.Location = new Point(22, 232);
            _statusLabel.Size = new Size(460, 20);

            _progress = new ProgressBar();
            _progress.Location = new Point(22, 254);
            _progress.Size = new Size(460, 18);

            _installBtn = new Button();
            _installBtn.Text = "Install";
            _installBtn.Location = new Point(308, 284);
            _installBtn.Size = new Size(85, 30);
            _installBtn.BackColor = Color.FromArgb(229, 160, 13);
            _installBtn.ForeColor = Color.Black;
            _installBtn.FlatStyle = FlatStyle.Flat;
            _installBtn.Click += OnInstallClick;

            _cancelBtn = new Button();
            _cancelBtn.Text = "Cancel";
            _cancelBtn.Location = new Point(400, 284);
            _cancelBtn.Size = new Size(82, 30);
            _cancelBtn.FlatStyle = FlatStyle.Flat;
            _cancelBtn.Click += delegate { Close(); };

            Controls.AddRange(new Control[]
            {
                logoBox, title, sub, dirLbl, _dirBox, browseBtn,
                _chkDesktop, _chkStartMenu, _chkLaunch,
                _statusLabel, _progress, _installBtn, _cancelBtn
            });
        }

        private void OnInstallClick(object sender, EventArgs e)
        {
            _installBtn.Enabled = false;
            _cancelBtn.Enabled = false;
            string dir = _dirBox.Text.Trim();
            bool desk = _chkDesktop.Checked;
            bool menu = _chkStartMenu.Checked;
            bool launch = _chkLaunch.Checked;

            System.Threading.Thread worker = new System.Threading.Thread(delegate()
            {
                try
                {
                    Program.InstallPayload(dir, desk, menu, launch, delegate(int pct, string msg)
                    {
                        BeginInvoke((Action)delegate
                        {
                            _progress.Value = Math.Max(0, Math.Min(100, pct));
                            _statusLabel.Text = msg;
                        });
                    });
                    BeginInvoke((Action)delegate { Close(); });
                }
                catch (Exception ex)
                {
                    BeginInvoke((Action)delegate
                    {
                        MessageBox.Show("Installation failed: " + ex.Message, "Rendarr Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                        _installBtn.Enabled = true;
                        _cancelBtn.Enabled = true;
                    });
                }
            });
            worker.IsBackground = true;
            worker.Start();
        }
    }
}
