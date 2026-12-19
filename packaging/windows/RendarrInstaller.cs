using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RendarrInstaller
{
    internal sealed class InstallOptions
    {
        public string InstallDir;
        public bool CreateDesktopShortcut;
        public bool CreateStartMenuShortcut;
        public bool StartWithWindows;
        public bool PortableMode;
        public bool LaunchAfter;
        public bool OpenFolderAfter;
    }

    internal sealed class ExistingInstallInfo
    {
        public bool Found;
        public string InstallDir;
        public string InstalledVersion;
        public bool IsPortable;
    }

    internal sealed class PayloadSummary
    {
        public long TotalUncompressedBytes;
        public int FileCount;
    }

    internal static class NativeMethods
    {
        [DllImport("shell32.dll")]
        public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);

        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();
    }

    internal static class Program
    {
        internal const string PayloadResourceName = "rendarr-payload.zip";
        internal const string IconResourceName = "rendarr.ico";
        internal const string UninstallRegistrySubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Rendarr";

        [STAThread]
        private static int Main(string[] args)
        {
            try { NativeMethods.SetProcessDPIAware(); } catch { }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool silent = false;
            bool uninstall = false;
            bool noLaunch = false;
            bool noShortcuts = false;
            bool portable = false;
            bool autoStart = false;
            bool customDirProvided = false;

            string defaultDir = GetDefaultInstallDir();
            ExistingInstallInfo existing = DetectExistingInstall(defaultDir);
            string targetDir = existing.Found && !string.IsNullOrEmpty(existing.InstallDir)
                ? existing.InstallDir
                : defaultDir;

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
                else if (arg.Equals("/portable", StringComparison.OrdinalIgnoreCase) ||
                         arg.Equals("--portable", StringComparison.OrdinalIgnoreCase))
                {
                    portable = true;
                }
                else if (arg.Equals("/autostart", StringComparison.OrdinalIgnoreCase) ||
                         arg.Equals("--autostart", StringComparison.OrdinalIgnoreCase))
                {
                    autoStart = true;
                }
                else if (arg.StartsWith("/D=", StringComparison.OrdinalIgnoreCase))
                {
                    string raw = arg.Substring(3).Trim().Trim('"');
                    if (!string.IsNullOrEmpty(raw))
                    {
                        targetDir = raw;
                        customDirProvided = true;
                    }
                }
            }

            if (uninstall)
            {
                if (silent)
                {
                    try
                    {
                        PerformUninstall(targetDir, false, null);
                        return 0;
                    }
                    catch (Exception ex)
                    {
                        Console.Error.WriteLine(ex.Message);
                        return 1;
                    }
                }

                Application.Run(new InstallerForm(targetDir, existing, true));
                return 0;
            }

            if (silent)
            {
                try
                {
                    InstallOptions opts = new InstallOptions();
                    opts.InstallDir = targetDir;
                    opts.CreateDesktopShortcut = !noShortcuts;
                    opts.CreateStartMenuShortcut = !noShortcuts;
                    opts.StartWithWindows = autoStart;
                    opts.PortableMode = portable || (!customDirProvided && existing.IsPortable);
                    opts.LaunchAfter = !noLaunch;
                    opts.OpenFolderAfter = false;
                    InstallPayload(opts, null);
                    return 0;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine(ex.Message);
                    return 1;
                }
            }

            Application.Run(new InstallerForm(targetDir, existing, false));
            return 0;
        }

        internal static string GetDefaultInstallDir()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs\\Rendarr"
            );
        }

        internal static string GetUserDataDir()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Rendarr"
            );
        }

        internal static string GetPackageVersion()
        {
            try
            {
                Assembly asm = Assembly.GetExecutingAssembly();
                object[] attrs = asm.GetCustomAttributes(typeof(AssemblyInformationalVersionAttribute), false);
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

            try
            {
                FileVersionInfo fvi = FileVersionInfo.GetVersionInfo(Application.ExecutablePath);
                if (!string.IsNullOrEmpty(fvi.ProductVersion))
                {
                    return fvi.ProductVersion.Trim();
                }
            }
            catch { }

            return "0.3.1";
        }

        internal static Icon LoadAppIcon(Size targetSize)
        {
            try
            {
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream(IconResourceName))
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
                Icon associated = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (associated != null) return associated;
            }
            catch { }

            return SystemIcons.Application;
        }

        internal static PayloadSummary InspectPayload()
        {
            PayloadSummary summary = new PayloadSummary();
            try
            {
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream(PayloadResourceName))
                {
                    if (resStream == null) return summary;
                    using (ZipArchive archive = new ZipArchive(resStream, ZipArchiveMode.Read))
                    {
                        foreach (ZipArchiveEntry entry in archive.Entries)
                        {
                            if (!string.IsNullOrEmpty(entry.Name))
                            {
                                summary.FileCount++;
                                summary.TotalUncompressedBytes += entry.Length;
                            }
                        }
                    }
                }
            }
            catch
            {
                summary.TotalUncompressedBytes = 140L * 1024L * 1024L;
                summary.FileCount = 0;
            }
            return summary;
        }

        internal static ExistingInstallInfo DetectExistingInstall(string defaultDir)
        {
            ExistingInstallInfo info = new ExistingInstallInfo();
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistrySubKey))
                {
                    if (key != null)
                    {
                        string loc = key.GetValue("InstallLocation") as string;
                        string ver = key.GetValue("DisplayVersion") as string;
                        if (!string.IsNullOrWhiteSpace(loc))
                        {
                            info.InstallDir = loc.Trim();
                            info.InstalledVersion = string.IsNullOrWhiteSpace(ver) ? "" : ver.Trim();
                            info.Found = Directory.Exists(info.InstallDir)
                                && File.Exists(Path.Combine(info.InstallDir, "Rendarr.exe"));
                        }
                    }
                }
            }
            catch { }

            if (!info.Found && Directory.Exists(defaultDir) && File.Exists(Path.Combine(defaultDir, "Rendarr.exe")))
            {
                info.Found = true;
                info.InstallDir = defaultDir;
                info.InstalledVersion = ReadInstalledVersion(defaultDir, "");
            }

            if (info.Found && !string.IsNullOrEmpty(info.InstallDir))
            {
                if (string.IsNullOrEmpty(info.InstalledVersion))
                {
                    info.InstalledVersion = ReadInstalledVersion(info.InstallDir, "");
                }
                info.IsPortable = File.Exists(Path.Combine(info.InstallDir, "portable.txt"));
            }

            return info;
        }

        internal static List<Process> FindRunningProcesses(string installDir)
        {
            List<Process> matches = new List<Process>();
            string normalizedDir = "";
            try
            {
                if (!string.IsNullOrWhiteSpace(installDir))
                {
                    normalizedDir = EnsureTrailingSeparator(Path.GetFullPath(installDir));
                }
            }
            catch { }

            Process[] all = Process.GetProcesses();
            foreach (Process p in all)
            {
                bool keep = false;
                try
                {
                    if (p.Id == Process.GetCurrentProcess().Id) continue;
                    string name = (p.ProcessName ?? "").ToLowerInvariant();
                    if (name == "rendarr")
                    {
                        matches.Add(p);
                        keep = true;
                        continue;
                    }
                    if (!string.IsNullOrEmpty(normalizedDir) && (name == "python" || name == "pythonw"))
                    {
                        string filePath = "";
                        try { filePath = p.MainModule != null ? p.MainModule.FileName : ""; } catch { }
                        if (!string.IsNullOrEmpty(filePath) &&
                            filePath.StartsWith(normalizedDir, StringComparison.OrdinalIgnoreCase))
                        {
                            matches.Add(p);
                            keep = true;
                        }
                    }
                }
                catch { }
                finally
                {
                    if (!keep)
                    {
                        try { p.Dispose(); } catch { }
                    }
                }
            }
            return matches;
        }

        internal static void StopRunningProcesses(string installDir, Action<string> logCallback)
        {
            List<Process> running = FindRunningProcesses(installDir);
            if (running.Count == 0) return;

            if (logCallback != null)
            {
                logCallback(string.Format("Stopping {0} running Rendarr process(es)...", running.Count));
            }

            foreach (Process p in running)
            {
                try
                {
                    if (!p.HasExited)
                    {
                        p.CloseMainWindow();
                    }
                }
                catch { }
            }

            Thread.Sleep(500);

            foreach (Process p in running)
            {
                try
                {
                    if (!p.HasExited)
                    {
                        p.Kill();
                        p.WaitForExit(4000);
                    }
                }
                catch { }
                finally
                {
                    try { p.Dispose(); } catch { }
                }
            }

            Thread.Sleep(300);
        }

        internal static void InstallPayload(
            InstallOptions options,
            Action<int, string, string> progressCallback
        )
        {
            string installDir = Path.GetFullPath(options.InstallDir.Trim());
            string installDirWithSep = EnsureTrailingSeparator(installDir);

            ReportProgress(progressCallback, 4, "Checking running instances...", "Preparing target directory: " + installDir);
            StopRunningProcesses(installDir, delegate(string msg)
            {
                ReportProgress(progressCallback, 8, "Stopping running Rendarr...", msg);
            });

            Directory.CreateDirectory(installDir);

            string tempZip = Path.Combine(Path.GetTempPath(), "rendarr-payload-" + Guid.NewGuid().ToString("N") + ".zip");
            long installedBytes = 0;

            try
            {
                ReportProgress(progressCallback, 12, "Reading installation package...", "Unpacking embedded payload resource...");
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream(PayloadResourceName))
                {
                    if (resStream == null)
                    {
                        throw new InvalidOperationException("Embedded payload " + PayloadResourceName + " was not found.");
                    }
                    using (FileStream fs = File.Create(tempZip))
                    {
                        resStream.CopyTo(fs);
                    }
                }

                ReportProgress(progressCallback, 18, "Extracting Rendarr files...", "Opening archive...");
                using (ZipArchive archive = ZipFile.OpenRead(tempZip))
                {
                    int totalFiles = 0;
                    foreach (ZipArchiveEntry e in archive.Entries)
                    {
                        if (!string.IsNullOrEmpty(e.Name)) totalFiles++;
                    }
                    if (totalFiles < 1) totalFiles = 1;

                    int processed = 0;
                    int lastReportedPct = -1;

                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string destPath = Path.GetFullPath(Path.Combine(installDir, entry.FullName));
                        if (!destPath.StartsWith(installDirWithSep, StringComparison.OrdinalIgnoreCase))
                        {
                            continue;
                        }

                        if (string.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(destPath);
                            continue;
                        }

                        Directory.CreateDirectory(Path.GetDirectoryName(destPath));
                        ExtractEntryWithRetry(entry, destPath);
                        installedBytes += entry.Length;
                        processed++;

                        int pct = 18 + (int)Math.Round((processed / (double)totalFiles) * 68.0);
                        if (pct != lastReportedPct || processed == totalFiles || processed % 40 == 0)
                        {
                            lastReportedPct = pct;
                            string stage = string.Format("Extracting files ({0:N0} / {1:N0})...", processed, totalFiles);
                            ReportProgress(progressCallback, pct, stage, entry.FullName);
                        }
                    }
                }

                string portableMarker = Path.Combine(installDir, "portable.txt");
                if (options.PortableMode)
                {
                    File.WriteAllText(
                        portableMarker,
                        "Portable mode enabled. Data, logs, and webview profile are stored in this directory.\r\n"
                    );
                }
                else if (File.Exists(portableMarker))
                {
                    try { File.Delete(portableMarker); } catch { }
                }

                ReportProgress(progressCallback, 90, "Creating shortcuts...", "Configuring Desktop, Start Menu, and Startup shortcuts...");
                string exePath = Path.Combine(installDir, "Rendarr.exe");
                string icoPath = Path.Combine(installDir, "rendarr.ico");
                string iconLocation = File.Exists(icoPath) ? icoPath + ",0" : exePath + ",0";

                string desktopLnk = GetDesktopShortcutPath();
                if (options.CreateDesktopShortcut)
                {
                    CreateShortcut(desktopLnk, exePath, installDir, "", "Rendarr Media Automation Desktop", iconLocation);
                }
                else
                {
                    TryDeleteFile(desktopLnk);
                }

                string startMenuLnk = GetStartMenuShortcutPath();
                string startMenuDir = GetStartMenuFolderPath();
                if (options.CreateStartMenuShortcut)
                {
                    CreateShortcut(startMenuLnk, exePath, installDir, "", "Rendarr Media Automation Desktop", iconLocation);
                    if (Directory.Exists(startMenuDir))
                    {
                        try { Directory.Delete(startMenuDir, true); } catch { }
                    }
                }
                else
                {
                    TryDeleteFile(startMenuLnk);
                }

                string startupLnk = GetStartupShortcutPath();
                if (options.StartWithWindows)
                {
                    CreateShortcut(
                        startupLnk,
                        exePath,
                        installDir,
                        "--minimized",
                        "Start Rendarr Desktop in system tray",
                        iconLocation
                    );
                }
                else
                {
                    TryDeleteFile(startupLnk);
                }

                try { NativeMethods.SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero); } catch { }

                ReportProgress(progressCallback, 96, "Registering uninstaller...", "Writing Windows Apps & Features metadata...");
                WriteUninstallMetadata(installDir, installedBytes);

                ReportProgress(progressCallback, 100, "Installation complete!", "Rendarr Desktop is ready.");

                if (options.LaunchAfter && File.Exists(exePath))
                {
                    LaunchInstalledApp(exePath, installDir);
                }
            }
            finally
            {
                TryDeleteFile(tempZip);
            }
        }

        internal static void LaunchInstalledApp(string exePath, string workingDir)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = exePath;
                psi.WorkingDirectory = workingDir;
                psi.UseShellExecute = true;
                Process.Start(psi);
            }
            catch { }
        }

        internal static void PerformUninstall(
            string installDir,
            bool removeUserData,
            Action<int, string, string> progressCallback
        )
        {
            ReportProgress(progressCallback, 10, "Stopping Rendarr processes...", "Checking running background services...");
            StopRunningProcesses(installDir, delegate(string msg)
            {
                ReportProgress(progressCallback, 25, "Stopping Rendarr processes...", msg);
            });

            ReportProgress(progressCallback, 45, "Removing shortcuts...", "Cleaning Desktop, Start Menu, and Startup links...");
            TryDeleteFile(GetDesktopShortcutPath());
            TryDeleteFile(GetStartMenuShortcutPath());
            TryDeleteFile(GetStartupShortcutPath());
            string startMenuDir = GetStartMenuFolderPath();
            if (Directory.Exists(startMenuDir))
            {
                try { Directory.Delete(startMenuDir, true); } catch { }
            }
            try { NativeMethods.SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero); } catch { }

            ReportProgress(progressCallback, 65, "Cleaning registry entries...", "Removing Windows Apps & Features registration...");
            try { Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistrySubKey, false); } catch { }

            ReportProgress(progressCallback, 80, "Removing application files...", "Deleting " + installDir);
            if (!string.IsNullOrWhiteSpace(installDir) && Directory.Exists(installDir))
            {
                Directory.Delete(installDir, true);
            }

            if (removeUserData)
            {
                string userData = GetUserDataDir();
                ReportProgress(progressCallback, 92, "Removing user data...", "Deleting " + userData);
                if (Directory.Exists(userData))
                {
                    Directory.Delete(userData, true);
                }
            }

            ReportProgress(progressCallback, 100, "Uninstall complete.", "Rendarr has been removed from your computer.");
        }

        private static void ExtractEntryWithRetry(ZipArchiveEntry entry, string destPath)
        {
            Exception lastErr = null;
            for (int attempt = 0; attempt < 3; attempt++)
            {
                try
                {
                    entry.ExtractToFile(destPath, true);
                    return;
                }
                catch (Exception ex)
                {
                    lastErr = ex;
                    Thread.Sleep(150);
                }
            }
            if (lastErr != null) throw lastErr;
        }

        private static void ReportProgress(Action<int, string, string> cb, int pct, string stage, string detail)
        {
            if (cb != null)
            {
                cb(pct, stage, detail);
            }
        }

        private static string EnsureTrailingSeparator(string path)
        {
            if (string.IsNullOrEmpty(path)) return "";
            if (path.EndsWith(Path.DirectorySeparatorChar.ToString()) ||
                path.EndsWith(Path.AltDirectorySeparatorChar.ToString()))
            {
                return path;
            }
            return path + Path.DirectorySeparatorChar;
        }

        private static void TryDeleteFile(string path)
        {
            try
            {
                if (!string.IsNullOrEmpty(path) && File.Exists(path))
                {
                    File.Delete(path);
                }
            }
            catch { }
        }

        private static string GetDesktopShortcutPath()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "Rendarr.lnk"
            );
        }

        private static string GetStartMenuShortcutPath()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Programs),
                "Rendarr.lnk"
            );
        }

        private static string GetStartMenuFolderPath()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Programs),
                "Rendarr"
            );
        }

        internal static string GetStartupShortcutPath()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Startup),
                "Rendarr.lnk"
            );
        }

        private static void CreateShortcut(
            string shortcutPath,
            string targetPath,
            string workingDir,
            string arguments,
            string description,
            string iconLocation
        )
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
                if (!string.IsNullOrEmpty(arguments))
                {
                    scType.InvokeMember("Arguments", BindingFlags.SetProperty, null, shortcut, new object[] { arguments });
                }
                scType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { description });
                if (!string.IsNullOrEmpty(iconLocation))
                {
                    scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { iconLocation });
                }
                scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
            }
            catch { }
        }

        private static string ReadInstalledVersion(string installDir, string fallback)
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
            return fallback;
        }

        private static void WriteUninstallMetadata(string installDir, long installedBytes)
        {
            string uninstallBat = Path.Combine(installDir, "Uninstall.bat");
            string desktopLnk = GetDesktopShortcutPath();
            string startMenuLnk = GetStartMenuShortcutPath();
            string startMenuDir = GetStartMenuFolderPath();
            string startupLnk = GetStartupShortcutPath();

            string psStopCmd = string.Format(
                "powershell -NoProfile -Command \"Get-Process python,pythonw -ErrorAction SilentlyContinue | " +
                "Where-Object {{ $_.Path -and $_.Path.StartsWith('{0}', [StringComparison]::OrdinalIgnoreCase) }} | " +
                "Stop-Process -Force\" >nul 2>&1",
                installDir.Replace("'", "''")
            );

            string batContent = string.Join("\r\n", new string[]
            {
                "@echo off",
                "setlocal",
                "cd /d \"%TEMP%\"",
                "taskkill /F /IM Rendarr.exe >nul 2>&1",
                psStopCmd,
                string.Format("if exist \"{0}\" del /Q \"{0}\"", desktopLnk),
                string.Format("if exist \"{0}\" del /Q \"{0}\"", startMenuLnk),
                string.Format("if exist \"{0}\" del /Q \"{0}\"", startupLnk),
                string.Format("if exist \"{0}\" rmdir /S /Q \"{0}\"", startMenuDir),
                "reg delete \"HKCU\\" + UninstallRegistrySubKey + "\" /f >nul 2>&1",
                string.Format("start \"\" /B cmd /c \"ping 127.0.0.1 -n 2 >nul & rmdir /S /Q \"\"{0}\"\"\"", installDir),
                "endlocal"
            });
            File.WriteAllText(uninstallBat, batContent);

            string installedVersion = ReadInstalledVersion(installDir, GetPackageVersion());
            string exePath = Path.Combine(installDir, "Rendarr.exe");
            string icoPath = Path.Combine(installDir, "rendarr.ico");
            string displayIcon = File.Exists(icoPath) ? icoPath + ",0" : exePath + ",0";
            int estimatedKb = (int)Math.Max(1024L, installedBytes / 1024L);

            try
            {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallRegistrySubKey))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayName", "Rendarr");
                        key.SetValue("DisplayVersion", installedVersion);
                        key.SetValue("Publisher", "Rendarr");
                        key.SetValue("DisplayIcon", displayIcon);
                        key.SetValue("InstallLocation", installDir);
                        key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
                        key.SetValue("EstimatedSize", estimatedKb, RegistryValueKind.DWord);
                        key.SetValue("UninstallString", "\"" + uninstallBat + "\"");
                        key.SetValue("QuietUninstallString", "cmd.exe /c \"" + uninstallBat + "\"");
                        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                    }
                }
            }
            catch { }
        }

        internal static string FormatBytes(long bytes)
        {
            if (bytes >= 1024L * 1024L * 1024L)
            {
                return string.Format("{0:0.0} GB", bytes / (1024.0 * 1024.0 * 1024.0));
            }
            if (bytes >= 1024L * 1024L)
            {
                return string.Format("{0:0.0} MB", bytes / (1024.0 * 1024.0));
            }
            if (bytes >= 1024L)
            {
                return string.Format("{0:0} KB", bytes / 1024.0);
            }
            return string.Format("{0} B", bytes);
        }
    }

    internal sealed class SmoothProgressBar : Control
    {
        private int _value;
        private readonly Color _trackColor = Color.FromArgb(14, 17, 24);
        private readonly Color _borderColor = Color.FromArgb(42, 51, 70);
        private readonly Color _fillStart = Color.FromArgb(229, 160, 13);
        private readonly Color _fillEnd = Color.FromArgb(245, 185, 45);

        public SmoothProgressBar()
        {
            SetStyle(
                ControlStyles.AllPaintingInWmPaint |
                ControlStyles.OptimizedDoubleBuffer |
                ControlStyles.ResizeRedraw |
                ControlStyles.UserPaint,
                true
            );
            Size = new Size(400, 18);
        }

        public int Value
        {
            get { return _value; }
            set
            {
                int clamped = Math.Max(0, Math.Min(100, value));
                if (_value != clamped)
                {
                    _value = clamped;
                    Invalidate();
                }
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);

            using (SolidBrush trackBrush = new SolidBrush(_trackColor))
            {
                g.FillRectangle(trackBrush, rect);
            }

            if (_value > 0)
            {
                int fillWidth = (int)Math.Round(((Width - 2) * _value) / 100.0);
                if (fillWidth > 0)
                {
                    Rectangle fillRect = new Rectangle(1, 1, fillWidth, Math.Max(1, Height - 2));
                    using (LinearGradientBrush grad = new LinearGradientBrush(
                        fillRect, _fillStart, _fillEnd, LinearGradientMode.Horizontal))
                    {
                        g.FillRectangle(grad, fillRect);
                    }
                }
            }

            using (Pen borderPen = new Pen(_borderColor, 1f))
            {
                g.DrawRectangle(borderPen, rect);
            }
        }
    }

    internal sealed class StepRailPanel : Panel
    {
        private string[] _steps = new string[0];
        private int _activeIndex;
        private readonly string _version;
        private readonly Image _logoImage;

        private readonly Color _railBg = Color.FromArgb(14, 17, 25);
        private readonly Color _railBorder = Color.FromArgb(36, 43, 58);
        private readonly Color _accent = Color.FromArgb(229, 160, 13);
        private readonly Color _doneColor = Color.FromArgb(34, 197, 94);
        private readonly Color _mutedText = Color.FromArgb(132, 144, 166);
        private readonly Color _futureCircle = Color.FromArgb(38, 46, 62);

        public StepRailPanel(string version, Image logoImage)
        {
            _version = version;
            _logoImage = logoImage;
            DoubleBuffered = true;
            Dock = DockStyle.Left;
            Width = 196;
            BackColor = _railBg;
        }

        public void SetSteps(string[] steps, int activeIndex)
        {
            _steps = steps ?? new string[0];
            _activeIndex = activeIndex;
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;

            using (Pen borderPen = new Pen(_railBorder, 1f))
            {
                g.DrawLine(borderPen, Width - 1, 0, Width - 1, Height);
            }

            if (_logoImage != null)
            {
                g.DrawImage(_logoImage, new Rectangle(22, 22, 36, 36));
            }

            using (Font brandFont = new Font("Segoe UI", 12.5f, FontStyle.Bold))
            using (SolidBrush whiteBrush = new SolidBrush(Color.White))
            {
                g.DrawString("Rendarr", brandFont, whiteBrush, new PointF(66, 20));
            }

            using (Font verFont = new Font("Segoe UI", 8.5f, FontStyle.Regular))
            using (SolidBrush mutedBrush = new SolidBrush(_mutedText))
            {
                g.DrawString("Desktop v" + _version, verFont, mutedBrush, new PointF(67, 43));
            }

            using (Pen divPen = new Pen(_railBorder, 1f))
            {
                g.DrawLine(divPen, 20, 74, Width - 20, 74);
            }

            int startY = 96;
            int stepSpacing = 44;

            using (Font stepActiveFont = new Font("Segoe UI", 9.25f, FontStyle.Bold))
            using (Font stepFont = new Font("Segoe UI", 9.25f, FontStyle.Regular))
            using (Font numFont = new Font("Segoe UI", 8.25f, FontStyle.Bold))
            {
                for (int i = 0; i < _steps.Length; i++)
                {
                    int y = startY + (i * stepSpacing);
                    bool isDone = i < _activeIndex;
                    bool isActive = i == _activeIndex;

                    if (i < _steps.Length - 1)
                    {
                        Color lineCol = isDone ? _doneColor : _railBorder;
                        using (Pen connPen = new Pen(lineCol, 1.5f))
                        {
                            g.DrawLine(connPen, 31, y + 22, 31, y + stepSpacing);
                        }
                    }

                    Rectangle circleRect = new Rectangle(20, y, 22, 22);
                    if (isDone)
                    {
                        using (SolidBrush b = new SolidBrush(_doneColor))
                        {
                            g.FillEllipse(b, circleRect);
                        }
                        using (Pen checkPen = new Pen(Color.FromArgb(14, 17, 25), 2f))
                        {
                            g.DrawLines(checkPen, new Point[]
                            {
                                new Point(26, y + 11),
                                new Point(30, y + 15),
                                new Point(36, y + 7)
                            });
                        }
                    }
                    else if (isActive)
                    {
                        using (SolidBrush b = new SolidBrush(_accent))
                        {
                            g.FillEllipse(b, circleRect);
                        }
                        using (SolidBrush numBrush = new SolidBrush(Color.FromArgb(17, 19, 24)))
                        using (StringFormat sf = new StringFormat())
                        {
                            sf.Alignment = StringAlignment.Center;
                            sf.LineAlignment = StringAlignment.Center;
                            g.DrawString((i + 1).ToString(), numFont, numBrush, circleRect, sf);
                        }
                    }
                    else
                    {
                        using (SolidBrush b = new SolidBrush(_futureCircle))
                        {
                            g.FillEllipse(b, circleRect);
                        }
                        using (SolidBrush numBrush = new SolidBrush(_mutedText))
                        using (StringFormat sf = new StringFormat())
                        {
                            sf.Alignment = StringAlignment.Center;
                            sf.LineAlignment = StringAlignment.Center;
                            g.DrawString((i + 1).ToString(), numFont, numBrush, circleRect, sf);
                        }
                    }

                    Color labelCol = isActive ? Color.White : (isDone ? Color.FromArgb(208, 216, 230) : _mutedText);
                    Font f = isActive ? stepActiveFont : stepFont;
                    using (SolidBrush labelBrush = new SolidBrush(labelCol))
                    {
                        g.DrawString(_steps[i], f, labelBrush, new PointF(50, y + 3));
                    }
                }
            }

            using (Font footFont = new Font("Segoe UI", 8f, FontStyle.Regular))
            using (SolidBrush footBrush = new SolidBrush(Color.FromArgb(95, 107, 128)))
            {
                g.DrawString("Setup Wizard", footFont, footBrush, new PointF(22, Height - 32));
            }
        }
    }

    internal sealed class InstallerForm : Form
    {
        private enum WizardPage
        {
            Welcome = 0,
            LocationAndOptions = 1,
            ReadyToInstall = 2,
            Installing = 3,
            Complete = 4,
            UninstallConfirm = 5,
            Uninstalling = 6,
            UninstallComplete = 7
        }

        private static readonly Color BgMain = Color.FromArgb(20, 24, 33);
        private static readonly Color BgCard = Color.FromArgb(27, 33, 46);
        private static readonly Color BgInput = Color.FromArgb(14, 17, 24);
        private static readonly Color BorderSubtle = Color.FromArgb(44, 53, 72);
        private static readonly Color AccentGold = Color.FromArgb(229, 160, 13);
        private static readonly Color TextPrimary = Color.FromArgb(244, 246, 250);
        private static readonly Color TextMuted = Color.FromArgb(158, 170, 190);
        private static readonly Color OkGreen = Color.FromArgb(34, 197, 94);
        private static readonly Color WarnAmber = Color.FromArgb(245, 158, 11);
        private static readonly Color ErrRed = Color.FromArgb(239, 68, 68);

        private readonly string _packageVersion;
        private readonly ExistingInstallInfo _existingInstall;
        private readonly PayloadSummary _payloadSummary;
        private readonly string _defaultDir;

        private readonly StepRailPanel _rail;
        private readonly Label _headerTitle;
        private readonly Label _headerSubtitle;
        private readonly Panel _contentHost;
        private readonly Button _backBtn;
        private readonly Button _nextBtn;
        private readonly Button _cancelBtn;

        private Panel _pageWelcome;
        private Panel _pageLocation;
        private Panel _pageReady;
        private Panel _pageInstalling;
        private Panel _pageComplete;
        private Panel _pageUninstallConfirm;

        private TextBox _dirBox;
        private Label _spaceRequiredLbl;
        private Label _spaceAvailableLbl;
        private Label _dirValidationLbl;
        private CheckBox _chkDesktop;
        private CheckBox _chkStartMenu;
        private CheckBox _chkStartup;
        private CheckBox _chkPortable;

        private Label _summaryTextLbl;
        private Label _runningNoticeLbl;

        private Label _installStageLbl;
        private Label _installPercentLbl;
        private SmoothProgressBar _progressBar;
        private TextBox _logBox;

        private Label _completeBadgeLbl;
        private Label _completeHeadingLbl;
        private Label _completeDetailsLbl;
        private CheckBox _chkLaunchAfter;
        private CheckBox _chkOpenFolderAfter;

        private CheckBox _chkRemoveUserData;
        private Label _uninstallBodyLbl;

        private WizardPage _currentPage;
        private bool _operationRunning;
        private bool _operationSucceeded;
        private string _lastErrorMessage = "";

        public InstallerForm(string initialDir, ExistingInstallInfo existing, bool startInUninstallMode)
        {
            _defaultDir = Program.GetDefaultInstallDir();
            _packageVersion = Program.GetPackageVersion();
            _existingInstall = existing ?? new ExistingInstallInfo();
            _payloadSummary = Program.InspectPayload();

            Icon appIcon = Program.LoadAppIcon(new Size(48, 48));
            Image logoBmp = null;
            try { logoBmp = appIcon.ToBitmap(); } catch { }

            Text = "Rendarr Setup v" + _packageVersion;
            Icon = appIcon;
            Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(680, 470);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = BgMain;
            ForeColor = TextPrimary;
            DoubleBuffered = true;

            _rail = new StepRailPanel(_packageVersion, logoBmp);
            Controls.Add(_rail);

            Panel rightRoot = new Panel();
            rightRoot.Dock = DockStyle.Fill;
            rightRoot.BackColor = BgMain;
            Controls.Add(rightRoot);
            rightRoot.BringToFront();

            Panel headerPanel = new Panel();
            headerPanel.Dock = DockStyle.Top;
            headerPanel.Height = 76;
            headerPanel.BackColor = BgMain;
            headerPanel.Paint += delegate(object s, PaintEventArgs e)
            {
                using (Pen p = new Pen(BorderSubtle, 1f))
                {
                    e.Graphics.DrawLine(p, 0, headerPanel.Height - 1, headerPanel.Width, headerPanel.Height - 1);
                }
            };

            _headerTitle = new Label();
            _headerTitle.Font = new Font("Segoe UI", 14.5f, FontStyle.Bold);
            _headerTitle.ForeColor = TextPrimary;
            _headerTitle.Location = new Point(24, 14);
            _headerTitle.Size = new Size(436, 28);

            _headerSubtitle = new Label();
            _headerSubtitle.Font = new Font("Segoe UI", 9f, FontStyle.Regular);
            _headerSubtitle.ForeColor = TextMuted;
            _headerSubtitle.Location = new Point(24, 44);
            _headerSubtitle.Size = new Size(436, 22);

            headerPanel.Controls.Add(_headerTitle);
            headerPanel.Controls.Add(_headerSubtitle);

            Panel footerPanel = new Panel();
            footerPanel.Dock = DockStyle.Bottom;
            footerPanel.Height = 58;
            footerPanel.BackColor = BgMain;
            footerPanel.Paint += delegate(object s, PaintEventArgs e)
            {
                using (Pen p = new Pen(BorderSubtle, 1f))
                {
                    e.Graphics.DrawLine(p, 0, 0, footerPanel.Width, 0);
                }
            };

            _backBtn = CreateSecondaryButton("< Back", 174, 13, 86);
            _backBtn.Click += OnBackClick;

            _nextBtn = CreatePrimaryButton("Next >", 268, 13, 102);
            _nextBtn.Click += OnNextClick;

            _cancelBtn = CreateSecondaryButton("Cancel", 378, 13, 82);
            _cancelBtn.Click += delegate { Close(); };

            footerPanel.Controls.Add(_backBtn);
            footerPanel.Controls.Add(_nextBtn);
            footerPanel.Controls.Add(_cancelBtn);

            _contentHost = new Panel();
            _contentHost.Dock = DockStyle.Fill;
            _contentHost.BackColor = BgMain;

            rightRoot.Controls.Add(_contentHost);
            rightRoot.Controls.Add(headerPanel);
            rightRoot.Controls.Add(footerPanel);

            AcceptButton = _nextBtn;
            CancelButton = _cancelBtn;

            BuildPages(initialDir);
            NavigateTo(startInUninstallMode ? WizardPage.UninstallConfirm : WizardPage.Welcome);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_operationRunning)
            {
                e.Cancel = true;
                return;
            }
            base.OnFormClosing(e);
        }

        private void BuildPages(string initialDir)
        {
            _pageWelcome = BuildWelcomePage();
            _pageLocation = BuildLocationPage(initialDir);
            _pageReady = BuildReadyPage();
            _pageInstalling = BuildInstallingPage();
            _pageComplete = BuildCompletePage();
            _pageUninstallConfirm = BuildUninstallConfirmPage();

            Panel[] pages = new Panel[]
            {
                _pageWelcome, _pageLocation, _pageReady, _pageInstalling, _pageComplete, _pageUninstallConfirm
            };
            foreach (Panel p in pages)
            {
                p.Dock = DockStyle.Fill;
                p.Visible = false;
                _contentHost.Controls.Add(p);
            }
        }

        private Panel BuildWelcomePage()
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            int y = 18;
            if (_existingInstall.Found)
            {
                Panel upgradeCard = CreateCard(24, y, 436, 78);
                Label upgTitle = new Label();
                upgTitle.Text = string.IsNullOrEmpty(_existingInstall.InstalledVersion)
                    ? "Existing Installation Detected"
                    : string.Format("Upgrade Available (Installed: v{0})", _existingInstall.InstalledVersion);
                upgTitle.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
                upgTitle.ForeColor = AccentGold;
                upgTitle.Location = new Point(14, 10);
                upgTitle.Size = new Size(300, 20);

                Label upgDesc = new Label();
                upgDesc.Text = "Your library database, settings, and download queue will be preserved.";
                upgDesc.ForeColor = TextMuted;
                upgDesc.Font = new Font("Segoe UI", 8.75f);
                upgDesc.Location = new Point(14, 32);
                upgDesc.Size = new Size(406, 36);

                Button uninstallLink = CreateSecondaryButton("Uninstall...", 330, 10, 92);
                uninstallLink.Height = 26;
                uninstallLink.Font = new Font("Segoe UI", 8.25f, FontStyle.Regular);
                uninstallLink.Click += delegate { NavigateTo(WizardPage.UninstallConfirm); };

                upgradeCard.Controls.Add(upgTitle);
                upgradeCard.Controls.Add(upgDesc);
                upgradeCard.Controls.Add(uninstallLink);
                p.Controls.Add(upgradeCard);
                y += 92;
            }

            Label intro = new Label();
            intro.Text = "Rendarr unifies movies, TV series, torrent indexers, subtitles, and live browser streaming into a single local desktop app.";
            intro.ForeColor = TextPrimary;
            intro.Location = new Point(24, y);
            intro.Size = new Size(436, 40);
            p.Controls.Add(intro);
            y += 46;

            string[,] features = new string[,]
            {
                { "Movies & TV Series Library", "Automatic metadata, quality profiles, disk scanning, and file organization." },
                { "Built-in Torrent & Indexers", "7 ready-to-use public search sources plus zero-config torrent streaming." },
                { "Subtitles, Transcode & Mobile", "Multi-provider subtitle search, FFmpeg transcoding, and LAN mobile PWA." }
            };

            for (int i = 0; i < 3; i++)
            {
                Panel card = CreateCard(24, y, 436, _existingInstall.Found ? 50 : 60);
                Label ft = new Label();
                ft.Text = features[i, 0];
                ft.Font = new Font("Segoe UI", 9.25f, FontStyle.Bold);
                ft.ForeColor = TextPrimary;
                ft.Location = new Point(14, 7);
                ft.Size = new Size(408, 19);

                Label fd = new Label();
                fd.Text = features[i, 1];
                fd.Font = new Font("Segoe UI", 8.5f);
                fd.ForeColor = TextMuted;
                fd.Location = new Point(14, 27);
                fd.Size = new Size(408, 22);

                card.Controls.Add(ft);
                card.Controls.Add(fd);
                p.Controls.Add(card);
                y += (_existingInstall.Found ? 56 : 68);
            }

            return p;
        }

        private Panel BuildLocationPage(string initialDir)
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            Label dirLbl = new Label();
            dirLbl.Text = "Destination Folder";
            dirLbl.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            dirLbl.Location = new Point(24, 18);
            dirLbl.AutoSize = true;

            _dirBox = new TextBox();
            _dirBox.Text = initialDir;
            _dirBox.Location = new Point(24, 42);
            _dirBox.Size = new Size(346, 25);
            _dirBox.BackColor = BgInput;
            _dirBox.ForeColor = TextPrimary;
            _dirBox.BorderStyle = BorderStyle.FixedSingle;
            _dirBox.TextChanged += delegate { UpdateDiskSpaceAndValidation(); };

            Button browseBtn = CreateSecondaryButton("Browse...", 378, 41, 82);
            browseBtn.Height = 27;
            browseBtn.Click += delegate
            {
                using (FolderBrowserDialog fbd = new FolderBrowserDialog())
                {
                    fbd.Description = "Choose the folder where Rendarr Desktop should be installed.";
                    fbd.SelectedPath = Directory.Exists(_dirBox.Text) ? _dirBox.Text : _defaultDir;
                    if (fbd.ShowDialog() == DialogResult.OK)
                    {
                        _dirBox.Text = fbd.SelectedPath;
                    }
                }
            };

            Button resetDirBtn = new Button();
            resetDirBtn.Text = "Use default location";
            resetDirBtn.FlatStyle = FlatStyle.Flat;
            resetDirBtn.FlatAppearance.BorderSize = 0;
            resetDirBtn.ForeColor = AccentGold;
            resetDirBtn.BackColor = BgMain;
            resetDirBtn.Font = new Font("Segoe UI", 8.25f, FontStyle.Underline);
            resetDirBtn.Location = new Point(22, 70);
            resetDirBtn.Size = new Size(130, 22);
            resetDirBtn.TextAlign = ContentAlignment.MiddleLeft;
            resetDirBtn.Cursor = Cursors.Hand;
            resetDirBtn.Click += delegate { _dirBox.Text = _defaultDir; };

            Panel spaceCard = CreateCard(24, 96, 436, 56);
            _spaceRequiredLbl = new Label();
            _spaceRequiredLbl.Location = new Point(12, 8);
            _spaceRequiredLbl.Size = new Size(210, 18);
            _spaceRequiredLbl.Font = new Font("Segoe UI", 8.75f);
            _spaceRequiredLbl.ForeColor = TextPrimary;

            _spaceAvailableLbl = new Label();
            _spaceAvailableLbl.Location = new Point(224, 8);
            _spaceAvailableLbl.Size = new Size(200, 18);
            _spaceAvailableLbl.Font = new Font("Segoe UI", 8.75f);
            _spaceAvailableLbl.TextAlign = ContentAlignment.TopRight;

            _dirValidationLbl = new Label();
            _dirValidationLbl.Location = new Point(12, 30);
            _dirValidationLbl.Size = new Size(412, 18);
            _dirValidationLbl.Font = new Font("Segoe UI", 8.25f);

            spaceCard.Controls.Add(_spaceRequiredLbl);
            spaceCard.Controls.Add(_spaceAvailableLbl);
            spaceCard.Controls.Add(_dirValidationLbl);

            Label optLbl = new Label();
            optLbl.Text = "Shortcuts & Behavior";
            optLbl.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            optLbl.Location = new Point(24, 166);
            optLbl.AutoSize = true;

            _chkDesktop = CreateStyledCheckBox("Create Desktop shortcut", true, 24, 192);
            _chkStartMenu = CreateStyledCheckBox("Create Start Menu shortcut", true, 24, 220);
            bool hasStartup = File.Exists(Program.GetStartupShortcutPath());
            _chkStartup = CreateStyledCheckBox("Start Rendarr minimized when Windows starts", hasStartup, 24, 248);
            _chkPortable = CreateStyledCheckBox(
                "Portable mode (store database & settings inside install folder)",
                _existingInstall.IsPortable,
                24,
                276
            );

            p.Controls.AddRange(new Control[]
            {
                dirLbl, _dirBox, browseBtn, resetDirBtn, spaceCard,
                optLbl, _chkDesktop, _chkStartMenu, _chkStartup, _chkPortable
            });

            UpdateDiskSpaceAndValidation();
            return p;
        }

        private Panel BuildReadyPage()
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            Panel card = CreateCard(24, 18, 436, 214);
            _summaryTextLbl = new Label();
            _summaryTextLbl.Location = new Point(16, 14);
            _summaryTextLbl.Size = new Size(404, 186);
            _summaryTextLbl.Font = new Font("Segoe UI", 9.25f);
            _summaryTextLbl.ForeColor = TextPrimary;
            card.Controls.Add(_summaryTextLbl);

            _runningNoticeLbl = new Label();
            _runningNoticeLbl.Location = new Point(24, 244);
            _runningNoticeLbl.Size = new Size(436, 46);
            _runningNoticeLbl.Font = new Font("Segoe UI", 8.75f);
            _runningNoticeLbl.ForeColor = WarnAmber;
            _runningNoticeLbl.Visible = false;

            p.Controls.Add(card);
            p.Controls.Add(_runningNoticeLbl);
            return p;
        }

        private Panel BuildInstallingPage()
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            _installStageLbl = new Label();
            _installStageLbl.Text = "Preparing installation...";
            _installStageLbl.Font = new Font("Segoe UI", 9.75f, FontStyle.Bold);
            _installStageLbl.ForeColor = TextPrimary;
            _installStageLbl.Location = new Point(24, 20);
            _installStageLbl.Size = new Size(360, 22);

            _installPercentLbl = new Label();
            _installPercentLbl.Text = "0%";
            _installPercentLbl.Font = new Font("Segoe UI", 9.75f, FontStyle.Bold);
            _installPercentLbl.ForeColor = AccentGold;
            _installPercentLbl.Location = new Point(390, 20);
            _installPercentLbl.Size = new Size(70, 22);
            _installPercentLbl.TextAlign = ContentAlignment.TopRight;

            _progressBar = new SmoothProgressBar();
            _progressBar.Location = new Point(24, 48);
            _progressBar.Size = new Size(436, 18);

            Label logLbl = new Label();
            logLbl.Text = "Activity Log";
            logLbl.Font = new Font("Segoe UI", 8.5f, FontStyle.Bold);
            logLbl.ForeColor = TextMuted;
            logLbl.Location = new Point(24, 80);
            logLbl.AutoSize = true;

            _logBox = new TextBox();
            _logBox.Multiline = true;
            _logBox.ReadOnly = true;
            _logBox.ScrollBars = ScrollBars.Vertical;
            _logBox.BackColor = BgInput;
            _logBox.ForeColor = Color.FromArgb(190, 200, 218);
            _logBox.BorderStyle = BorderStyle.FixedSingle;
            _logBox.Font = new Font("Consolas", 8.25f);
            _logBox.Location = new Point(24, 102);
            _logBox.Size = new Size(436, 200);

            p.Controls.AddRange(new Control[]
            {
                _installStageLbl, _installPercentLbl, _progressBar, logLbl, _logBox
            });
            return p;
        }

        private Panel BuildCompletePage()
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            _completeBadgeLbl = new Label();
            _completeBadgeLbl.Location = new Point(24, 20);
            _completeBadgeLbl.Size = new Size(120, 24);
            _completeBadgeLbl.Font = new Font("Segoe UI", 8.5f, FontStyle.Bold);
            _completeBadgeLbl.TextAlign = ContentAlignment.MiddleCenter;

            _completeHeadingLbl = new Label();
            _completeHeadingLbl.Location = new Point(24, 52);
            _completeHeadingLbl.Size = new Size(436, 30);
            _completeHeadingLbl.Font = new Font("Segoe UI", 13f, FontStyle.Bold);
            _completeHeadingLbl.ForeColor = TextPrimary;

            Panel infoCard = CreateCard(24, 92, 436, 114);
            _completeDetailsLbl = new Label();
            _completeDetailsLbl.Location = new Point(14, 12);
            _completeDetailsLbl.Size = new Size(408, 90);
            _completeDetailsLbl.Font = new Font("Segoe UI", 9f);
            _completeDetailsLbl.ForeColor = TextMuted;
            infoCard.Controls.Add(_completeDetailsLbl);

            _chkLaunchAfter = CreateStyledCheckBox("Launch Rendarr Desktop now", true, 24, 224);
            _chkOpenFolderAfter = CreateStyledCheckBox("Open installation folder", false, 24, 252);

            p.Controls.AddRange(new Control[]
            {
                _completeBadgeLbl, _completeHeadingLbl, infoCard, _chkLaunchAfter, _chkOpenFolderAfter
            });
            return p;
        }

        private Panel BuildUninstallConfirmPage()
        {
            Panel p = new Panel();
            p.BackColor = BgMain;

            Panel card = CreateCard(24, 20, 436, 134);
            Label title = new Label();
            title.Text = "Remove Rendarr Desktop from this PC";
            title.Font = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            title.ForeColor = TextPrimary;
            title.Location = new Point(14, 12);
            title.Size = new Size(408, 22);

            _uninstallBodyLbl = new Label();
            _uninstallBodyLbl.Text = string.Format(
                "This will stop any running Rendarr processes, remove shortcuts, and delete program files from:\r\n\r\n{0}",
                _dirBox != null ? _dirBox.Text : _defaultDir
            );
            _uninstallBodyLbl.Font = new Font("Segoe UI", 8.75f);
            _uninstallBodyLbl.ForeColor = TextMuted;
            _uninstallBodyLbl.Location = new Point(14, 42);
            _uninstallBodyLbl.Size = new Size(408, 78);

            card.Controls.Add(title);
            card.Controls.Add(_uninstallBodyLbl);

            _chkRemoveUserData = CreateStyledCheckBox(
                "Also delete library database, settings, and downloads (" + Program.GetUserDataDir() + ")",
                false,
                24,
                172
            );
            _chkRemoveUserData.Width = 436;

            Label safeNote = new Label();
            safeNote.Text = "Leave unchecked if you plan to reinstall or upgrade Rendarr later.";
            safeNote.Font = new Font("Segoe UI", 8.25f);
            safeNote.ForeColor = TextMuted;
            safeNote.Location = new Point(44, 198);
            safeNote.Size = new Size(416, 20);

            p.Controls.AddRange(new Control[] { card, _chkRemoveUserData, safeNote });
            return p;
        }

        private Panel CreateCard(int x, int y, int w, int h)
        {
            Panel card = new Panel();
            card.Location = new Point(x, y);
            card.Size = new Size(w, h);
            card.BackColor = BgCard;
            card.Paint += delegate(object s, PaintEventArgs e)
            {
                using (Pen pen = new Pen(BorderSubtle, 1f))
                {
                    e.Graphics.DrawRectangle(pen, 0, 0, card.Width - 1, card.Height - 1);
                }
            };
            return card;
        }

        private CheckBox CreateStyledCheckBox(string text, bool isChecked, int x, int y)
        {
            CheckBox cb = new CheckBox();
            cb.Text = text;
            cb.Checked = isChecked;
            cb.Location = new Point(x, y);
            cb.Size = new Size(436, 24);
            cb.ForeColor = TextPrimary;
            cb.BackColor = BgMain;
            return cb;
        }

        private Button CreatePrimaryButton(string text, int x, int y, int w)
        {
            Button btn = new Button();
            btn.Text = text;
            btn.Location = new Point(x, y);
            btn.Size = new Size(w, 32);
            btn.BackColor = AccentGold;
            btn.ForeColor = Color.FromArgb(17, 19, 24);
            btn.Font = new Font("Segoe UI", 9.25f, FontStyle.Bold);
            btn.FlatStyle = FlatStyle.Flat;
            btn.FlatAppearance.BorderSize = 0;
            btn.Cursor = Cursors.Hand;
            return btn;
        }

        private Button CreateSecondaryButton(string text, int x, int y, int w)
        {
            Button btn = new Button();
            btn.Text = text;
            btn.Location = new Point(x, y);
            btn.Size = new Size(w, 32);
            btn.BackColor = BgCard;
            btn.ForeColor = TextPrimary;
            btn.Font = new Font("Segoe UI", 9f, FontStyle.Regular);
            btn.FlatStyle = FlatStyle.Flat;
            btn.FlatAppearance.BorderColor = BorderSubtle;
            btn.FlatAppearance.BorderSize = 1;
            btn.Cursor = Cursors.Hand;
            return btn;
        }

        private void NavigateTo(WizardPage page)
        {
            _currentPage = page;

            _pageWelcome.Visible = page == WizardPage.Welcome;
            _pageLocation.Visible = page == WizardPage.LocationAndOptions;
            _pageReady.Visible = page == WizardPage.ReadyToInstall;
            _pageInstalling.Visible = page == WizardPage.Installing || page == WizardPage.Uninstalling;
            _pageComplete.Visible = page == WizardPage.Complete || page == WizardPage.UninstallComplete;
            _pageUninstallConfirm.Visible = page == WizardPage.UninstallConfirm;

            string[] installSteps = new string[]
            {
                "Welcome",
                "Location & Options",
                "Ready to Install",
                "Installing",
                "Complete"
            };
            string[] uninstallSteps = new string[]
            {
                "Confirm Uninstall",
                "Removing Files",
                "Complete"
            };

            switch (page)
            {
                case WizardPage.Welcome:
                    _rail.SetSteps(installSteps, 0);
                    _headerTitle.Text = _existingInstall.Found ? "Upgrade Rendarr Desktop" : "Welcome to Rendarr Desktop";
                    _headerSubtitle.Text = string.Format("Version {0} — Setup Wizard", _packageVersion);
                    _backBtn.Visible = false;
                    _nextBtn.Visible = true;
                    _nextBtn.Enabled = true;
                    _nextBtn.Text = "Next >";
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = true;
                    _cancelBtn.Text = "Cancel";
                    break;

                case WizardPage.LocationAndOptions:
                    _rail.SetSteps(installSteps, 1);
                    _headerTitle.Text = "Location & Options";
                    _headerSubtitle.Text = "Choose where to install Rendarr and configure shortcuts.";
                    _backBtn.Visible = true;
                    _backBtn.Enabled = true;
                    _nextBtn.Visible = true;
                    _nextBtn.Text = "Next >";
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = true;
                    _cancelBtn.Text = "Cancel";
                    UpdateDiskSpaceAndValidation();
                    break;

                case WizardPage.ReadyToInstall:
                    _rail.SetSteps(installSteps, 2);
                    _headerTitle.Text = "Ready to Install";
                    _headerSubtitle.Text = "Review your installation settings before proceeding.";
                    PopulateSummary();
                    _backBtn.Visible = true;
                    _backBtn.Enabled = true;
                    _nextBtn.Visible = true;
                    _nextBtn.Enabled = true;
                    _nextBtn.Text = _existingInstall.Found ? "Upgrade" : "Install";
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = true;
                    _cancelBtn.Text = "Cancel";
                    break;

                case WizardPage.Installing:
                    _rail.SetSteps(installSteps, 3);
                    _headerTitle.Text = "Installing Rendarr";
                    _headerSubtitle.Text = "Please wait while Rendarr Desktop files are installed...";
                    _backBtn.Visible = false;
                    _nextBtn.Visible = false;
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = false;
                    break;

                case WizardPage.Complete:
                    _rail.SetSteps(installSteps, 4);
                    _headerTitle.Text = _operationSucceeded ? "Installation Complete" : "Installation Failed";
                    _headerSubtitle.Text = _operationSucceeded
                        ? "Rendarr Desktop has been installed successfully."
                        : "Setup encountered an error while installing files.";
                    ConfigureCompletePage(false);
                    _backBtn.Visible = !_operationSucceeded;
                    _backBtn.Enabled = !_operationSucceeded;
                    _nextBtn.Visible = _operationSucceeded;
                    _nextBtn.Enabled = _operationSucceeded;
                    _nextBtn.Text = "Finish";
                    _cancelBtn.Visible = !_operationSucceeded;
                    _cancelBtn.Enabled = true;
                    _cancelBtn.Text = "Close";
                    break;

                case WizardPage.UninstallConfirm:
                    _rail.SetSteps(uninstallSteps, 0);
                    _headerTitle.Text = "Uninstall Rendarr Desktop";
                    _headerSubtitle.Text = "Remove Rendarr application files and shortcuts.";
                    if (_uninstallBodyLbl != null && _dirBox != null)
                    {
                        _uninstallBodyLbl.Text = string.Format(
                            "This will stop any running Rendarr processes, remove shortcuts, and delete program files from:\r\n\r\n{0}",
                            _dirBox.Text.Trim()
                        );
                    }
                    _backBtn.Visible = false;
                    _nextBtn.Visible = true;
                    _nextBtn.Enabled = true;
                    _nextBtn.Text = "Uninstall";
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = true;
                    _cancelBtn.Text = "Cancel";
                    break;

                case WizardPage.Uninstalling:
                    _rail.SetSteps(uninstallSteps, 1);
                    _headerTitle.Text = "Uninstalling Rendarr";
                    _headerSubtitle.Text = "Removing files and registry registration...";
                    _backBtn.Visible = false;
                    _nextBtn.Visible = false;
                    _cancelBtn.Visible = true;
                    _cancelBtn.Enabled = false;
                    break;

                case WizardPage.UninstallComplete:
                    _rail.SetSteps(uninstallSteps, 2);
                    _headerTitle.Text = _operationSucceeded ? "Uninstall Complete" : "Uninstall Failed";
                    _headerSubtitle.Text = _operationSucceeded
                        ? "Rendarr Desktop has been removed."
                        : "Could not complete uninstallation.";
                    ConfigureCompletePage(true);
                    _backBtn.Visible = false;
                    _nextBtn.Visible = true;
                    _nextBtn.Enabled = true;
                    _nextBtn.Text = "Close";
                    _cancelBtn.Visible = false;
                    break;
            }
        }

        private void UpdateDiskSpaceAndValidation()
        {
            long reqBytes = _payloadSummary.TotalUncompressedBytes > 0
                ? _payloadSummary.TotalUncompressedBytes
                : 140L * 1024L * 1024L;
            string filesNote = _payloadSummary.FileCount > 0
                ? string.Format(" ({0:N0} files)", _payloadSummary.FileCount)
                : "";
            _spaceRequiredLbl.Text = "Required: ~" + Program.FormatBytes(reqBytes) + filesNote;

            string raw = (_dirBox.Text ?? "").Trim();
            bool valid = true;
            string message = "Ready to install to this location.";
            Color msgColor = TextMuted;

            if (string.IsNullOrEmpty(raw))
            {
                valid = false;
                message = "Please enter an installation directory.";
                msgColor = ErrRed;
                _spaceAvailableLbl.Text = "Available: --";
            }
            else
            {
                try
                {
                    if (!Path.IsPathRooted(raw))
                    {
                        valid = false;
                        message = "Path must be an absolute drive path (e.g. C:\\...).";
                        msgColor = ErrRed;
                        _spaceAvailableLbl.Text = "Available: --";
                    }
                    else
                    {
                        string root = Path.GetPathRoot(Path.GetFullPath(raw));
                        DriveInfo drive = new DriveInfo(root);
                        long free = drive.AvailableFreeSpace;
                        _spaceAvailableLbl.Text = string.Format("Free ({0}): {1}", root.TrimEnd('\\'), Program.FormatBytes(free));
                        _spaceAvailableLbl.ForeColor = free > reqBytes ? OkGreen : ErrRed;
                        if (free <= reqBytes)
                        {
                            valid = false;
                            message = "Not enough free disk space on " + root;
                            msgColor = ErrRed;
                        }
                    }
                }
                catch
                {
                    valid = false;
                    message = "Invalid installation path.";
                    msgColor = ErrRed;
                    _spaceAvailableLbl.Text = "Available: --";
                    _spaceAvailableLbl.ForeColor = ErrRed;
                }
            }

            _dirValidationLbl.Text = message;
            _dirValidationLbl.ForeColor = msgColor;
            if (_currentPage == WizardPage.LocationAndOptions)
            {
                _nextBtn.Enabled = valid;
            }
        }

        private void PopulateSummary()
        {
            List<string> shortcuts = new List<string>();
            if (_chkDesktop.Checked) shortcuts.Add("Desktop");
            if (_chkStartMenu.Checked) shortcuts.Add("Start Menu");
            if (_chkStartup.Checked) shortcuts.Add("Windows Startup");
            string shortcutText = shortcuts.Count > 0 ? string.Join(", ", shortcuts.ToArray()) : "None";

            string modeText = _chkPortable.Checked
                ? "Portable (data stored inside install folder)"
                : "Standard (data stored in " + Program.GetUserDataDir() + ")";

            string actionText = _existingInstall.Found && !string.IsNullOrEmpty(_existingInstall.InstalledVersion)
                ? string.Format("Upgrade v{0} -> v{1}", _existingInstall.InstalledVersion, _packageVersion)
                : "Fresh install v" + _packageVersion;

            _summaryTextLbl.Text = string.Format(
                "Action:          {0}\r\n\r\n" +
                "Install Folder:  {1}\r\n\r\n" +
                "Space Needed:    ~{2}\r\n\r\n" +
                "Shortcuts:       {3}\r\n\r\n" +
                "Data Mode:       {4}",
                actionText,
                _dirBox.Text.Trim(),
                Program.FormatBytes(_payloadSummary.TotalUncompressedBytes),
                shortcutText,
                modeText
            );

            List<Process> running = Program.FindRunningProcesses(_dirBox.Text.Trim());
            if (running.Count > 0)
            {
                _runningNoticeLbl.Text = string.Format(
                    "Note: {0} running Rendarr process(es) detected. Setup will stop them automatically before updating files.",
                    running.Count
                );
                _runningNoticeLbl.Visible = true;
            }
            else
            {
                _runningNoticeLbl.Visible = false;
            }
        }

        private void ConfigureCompletePage(bool isUninstall)
        {
            if (_operationSucceeded)
            {
                _completeBadgeLbl.Text = "SUCCESS";
                _completeBadgeLbl.BackColor = Color.FromArgb(20, 62, 39);
                _completeBadgeLbl.ForeColor = OkGreen;

                if (isUninstall)
                {
                    _completeHeadingLbl.Text = "Rendarr has been uninstalled";
                    _completeDetailsLbl.Text = _chkRemoveUserData.Checked
                        ? "Program files, shortcuts, registry entries, and local user data have been removed."
                        : "Program files, shortcuts, and registry entries have been removed.\r\nYour library data in " +
                          Program.GetUserDataDir() + " was preserved.";
                    _chkLaunchAfter.Visible = false;
                    _chkOpenFolderAfter.Visible = false;
                }
                else
                {
                    _completeHeadingLbl.Text = string.Format("Rendarr Desktop v{0} is ready!", _packageVersion);
                    _completeDetailsLbl.Text = string.Format(
                        "Installed to:\r\n{0}\r\n\r\n" +
                        "Rendarr runs in your Windows system tray and serves the web interface locally at http://127.0.0.1:7979.",
                        _dirBox.Text.Trim()
                    );
                    _chkLaunchAfter.Visible = true;
                    _chkOpenFolderAfter.Visible = true;
                }
            }
            else
            {
                _completeBadgeLbl.Text = "FAILED";
                _completeBadgeLbl.BackColor = Color.FromArgb(68, 25, 29);
                _completeBadgeLbl.ForeColor = ErrRed;
                _completeHeadingLbl.Text = isUninstall ? "Uninstallation failed" : "Installation failed";
                _completeDetailsLbl.Text = _lastErrorMessage;
                _chkLaunchAfter.Visible = false;
                _chkOpenFolderAfter.Visible = false;
            }
        }

        private void OnBackClick(object sender, EventArgs e)
        {
            if (_currentPage == WizardPage.LocationAndOptions)
            {
                NavigateTo(WizardPage.Welcome);
            }
            else if (_currentPage == WizardPage.ReadyToInstall)
            {
                NavigateTo(WizardPage.LocationAndOptions);
            }
            else if (_currentPage == WizardPage.Complete && !_operationSucceeded)
            {
                NavigateTo(WizardPage.LocationAndOptions);
            }
        }

        private void OnNextClick(object sender, EventArgs e)
        {
            switch (_currentPage)
            {
                case WizardPage.Welcome:
                    NavigateTo(WizardPage.LocationAndOptions);
                    break;
                case WizardPage.LocationAndOptions:
                    NavigateTo(WizardPage.ReadyToInstall);
                    break;
                case WizardPage.ReadyToInstall:
                    StartInstallWorker();
                    break;
                case WizardPage.Complete:
                    FinishInstall();
                    break;
                case WizardPage.UninstallConfirm:
                    StartUninstallWorker();
                    break;
                case WizardPage.UninstallComplete:
                    Close();
                    break;
            }
        }

        private void FinishInstall()
        {
            string dir = _dirBox.Text.Trim();
            if (_operationSucceeded)
            {
                if (_chkLaunchAfter.Checked)
                {
                    string exePath = Path.Combine(dir, "Rendarr.exe");
                    if (File.Exists(exePath))
                    {
                        Program.LaunchInstalledApp(exePath, dir);
                    }
                }
                if (_chkOpenFolderAfter.Checked && Directory.Exists(dir))
                {
                    try { Process.Start("explorer.exe", dir); } catch { }
                }
            }
            Close();
        }

        private void AppendLog(string message)
        {
            if (string.IsNullOrEmpty(message)) return;
            string line = string.Format("[{0:HH:mm:ss}] {1}\r\n", DateTime.Now, message);
            _logBox.AppendText(line);
        }

        private void StartInstallWorker()
        {
            InstallOptions opts = new InstallOptions();
            opts.InstallDir = _dirBox.Text.Trim();
            opts.CreateDesktopShortcut = _chkDesktop.Checked;
            opts.CreateStartMenuShortcut = _chkStartMenu.Checked;
            opts.StartWithWindows = _chkStartup.Checked;
            opts.PortableMode = _chkPortable.Checked;
            opts.LaunchAfter = false;
            opts.OpenFolderAfter = false;

            _operationRunning = true;
            _operationSucceeded = false;
            _lastErrorMessage = "";
            _progressBar.Value = 0;
            _installPercentLbl.Text = "0%";
            _installStageLbl.Text = "Starting installation...";
            _logBox.Clear();

            NavigateTo(WizardPage.Installing);

            Thread worker = new Thread(delegate()
            {
                try
                {
                    Program.InstallPayload(opts, delegate(int pct, string stage, string detail)
                    {
                        BeginInvoke((Action)delegate
                        {
                            _progressBar.Value = pct;
                            _installPercentLbl.Text = pct + "%";
                            _installStageLbl.Text = stage;
                            AppendLog(detail);
                        });
                    });
                    BeginInvoke((Action)delegate
                    {
                        _operationRunning = false;
                        _operationSucceeded = true;
                        NavigateTo(WizardPage.Complete);
                    });
                }
                catch (Exception ex)
                {
                    BeginInvoke((Action)delegate
                    {
                        _operationRunning = false;
                        _operationSucceeded = false;
                        _lastErrorMessage = ex.Message;
                        AppendLog("ERROR: " + ex.Message);
                        NavigateTo(WizardPage.Complete);
                    });
                }
            });
            worker.IsBackground = true;
            worker.Start();
        }

        private void StartUninstallWorker()
        {
            string dir = _dirBox != null ? _dirBox.Text.Trim() : _defaultDir;
            bool removeData = _chkRemoveUserData.Checked;

            _operationRunning = true;
            _operationSucceeded = false;
            _lastErrorMessage = "";
            _progressBar.Value = 0;
            _installPercentLbl.Text = "0%";
            _installStageLbl.Text = "Starting uninstall...";
            _logBox.Clear();

            NavigateTo(WizardPage.Uninstalling);

            Thread worker = new Thread(delegate()
            {
                try
                {
                    Program.PerformUninstall(dir, removeData, delegate(int pct, string stage, string detail)
                    {
                        BeginInvoke((Action)delegate
                        {
                            _progressBar.Value = pct;
                            _installPercentLbl.Text = pct + "%";
                            _installStageLbl.Text = stage;
                            AppendLog(detail);
                        });
                    });
                    BeginInvoke((Action)delegate
                    {
                        _operationRunning = false;
                        _operationSucceeded = true;
                        NavigateTo(WizardPage.UninstallComplete);
                    });
                }
                catch (Exception ex)
                {
                    BeginInvoke((Action)delegate
                    {
                        _operationRunning = false;
                        _operationSucceeded = false;
                        _lastErrorMessage = ex.Message;
                        AppendLog("ERROR: " + ex.Message);
                        NavigateTo(WizardPage.UninstallComplete);
                    });
                }
            });
            worker.IsBackground = true;
            worker.Start();
        }
    }
}
