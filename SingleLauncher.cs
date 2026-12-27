using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("半格裁切工具")]
[assembly: AssemblyProduct("HalfFrameCut")]
[assembly: AssemblyVersion("@VERSION@.0.0")]
[assembly: AssemblyFileVersion("@VERSION@.0.0")]

static class SingleLauncher
{
    const string Title = "半格裁切工具 @VERSION@";
    const string Build = "@VERSION@-@BUILD@";

    static Stream Resource(string name)
    {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
    }

    static string Digest(string file)
    {
        using (var hash = SHA256.Create())
        using (var stream = File.OpenRead(file))
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static string Child(string dir, string name)
    {
        string path = Path.GetFullPath(Path.Combine(dir, name));
        if (name.Contains(":") || Path.IsPathRooted(name) ||
            !path.StartsWith(dir + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("包内文件名无效。");
        return path;
    }

    static bool Complete(string root)
    {
        if (!Directory.Exists(root)) return false;
        using (var manifest = new StreamReader(Resource("manifest"), Encoding.UTF8))
        {
            string line;
            while ((line = manifest.ReadLine()) != null)
            {
                string[] fields = line.Split('\t');
                string path = Child(root, fields[2]);
                var file = new FileInfo(path);
                if (!file.Exists || file.Length != long.Parse(fields[1]) ||
                    (file.Attributes & FileAttributes.ReparsePoint) != 0 ||
                    Digest(path) != fields[0]) return false;
            }
        }
        return true;
    }

    static void Unpack(string root)
    {
        string stage = root + ".tmp-" + Guid.NewGuid().ToString("N").Substring(0, 12);
        Directory.CreateDirectory(stage);
        using (var zip = new ZipArchive(Resource("bundle"), ZipArchiveMode.Read))
        {
            foreach (ZipArchiveEntry item in zip.Entries)
            {
                string path = Child(stage, item.FullName);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (Stream input = item.Open())
                using (Stream output = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                    input.CopyTo(output);
            }
        }
        if (!Complete(stage)) throw new InvalidDataException("文件校验失败，请重新下载完整的 EXE。");
        // 只替换当前构建的目录，原有进度和其他版本保持不变。
        if (Directory.Exists(root)) Directory.Move(root, root + ".old-" + Guid.NewGuid().ToString("N"));
        Directory.Move(stage, root);
    }

    static void Prepare(string root, bool quiet)
    {
        using (var mutex = new Mutex(false, @"Local\HalfFrameCut-Setup-" + Build))
        {
            try {
                if (!mutex.WaitOne(TimeSpan.FromMinutes(3)))
                    throw new TimeoutException("另一个窗口正在准备程序文件，请稍后重试。");
            } catch (AbandonedMutexException) { }
            try
            {
                if (Complete(root)) return;
                if (quiet) { Unpack(root); return; }
                Application.EnableVisualStyles();
                using (var form = new Form {
                    Text = Title, StartPosition = FormStartPosition.CenterScreen,
                    ClientSize = new Size(376, 88), FormBorderStyle = FormBorderStyle.FixedDialog,
                    MaximizeBox = false, MinimizeBox = false, ControlBox = false,
                    BackColor = Color.White, AutoScaleMode = AutoScaleMode.Dpi })
                {
                    form.Controls.Add(new Label { Text = "正在解压并校验程序文件，完成后自动打开…",
                        TextAlign = ContentAlignment.MiddleCenter, Dock = DockStyle.Fill });
                    form.Controls.Add(new ProgressBar { Style = ProgressBarStyle.Marquee,
                        Dock = DockStyle.Bottom, Height = 8 });
                    Exception error = null;
                    form.Shown += async delegate {
                        try { await Task.Run(() => Unpack(root)); }
                        catch (Exception ex) { error = ex; }
                        form.Close();
                    };
                    Application.Run(form);
                    if (error != null) throw error;
                }
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    // 兼容已有安装使用的本机解释器。无旧进度、版本不匹配或不可用时使用随包副本。
    static string Runtime(string data, string bundled, bool forceBundled)
    {
        if (!forceBundled && File.Exists(Path.Combine(data, "state.json")))
        {
            string local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                @".dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python");
            try
            {
                foreach (string name in new[] { "pythonw.exe", "python312.dll", @"Lib\tkinter\__init__.py",
                    @"Lib\site-packages\PIL\__init__.py", @"Lib\site-packages\numpy\version.py",
                    @"Lib\site-packages\PIL\_version.py", @"tcl\tcl8.6\init.tcl" })
                {
                    string file = Path.Combine(local, name);
                    if (!File.Exists(file) || Digest(file) != Digest(Path.Combine(bundled, name)))
                        return bundled;
                }
                return local;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        return bundled;
    }

    // 双引号前的反斜线和参数末尾的反斜线必须加倍。
    static string Quote(string value)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\') { slashes++; continue; }
            result.Append('\\', c == '"' ? 2 * slashes + 1 : slashes);
            result.Append(c);
            slashes = 0;
        }
        return result.Append('\\', 2 * slashes).Append('"').ToString();
    }

    static int Launch(string app, string runtime, string local, string folder)
    {
        string args = "-I -B -X utf8 " + Quote(Path.Combine(app, "main.py"));
        if (folder != null) args += " --check " + Quote(folder);
        var start = new ProcessStartInfo(Path.Combine(runtime, "pythonw.exe"), args) {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = app
        };
        start.EnvironmentVariables["LOCALAPPDATA"] = local;
        start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, @"tcl\tcl8.6");
        start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, @"tcl\tk8.6");
        using (Process process = Process.Start(start))
        {
            if (folder == null) return 0;
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool bundledOnly = args.Length > 0 && args[0] == "--bundled";
        int index = bundledOnly ? 1 : 0;
        bool check = args.Length > index && args[index] == "--check";
        try
        {
            if (check && args.Length != index + 2) return 2;
            string folder = check ? Path.GetFullPath(args[index + 1]) : null;
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (String.IsNullOrWhiteSpace(local))
                local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrWhiteSpace(local)) throw new IOException("无法定位当前用户的本地应用目录。");
            string data = Path.GetFullPath(Path.Combine(local, "HalfFrameCut"));
            string root = Path.Combine(data, "versions", Build);
            Prepare(root, check);
            string runtime = Runtime(data, Path.Combine(root, "runtime"), bundledOnly);
            return Launch(Path.Combine(root, "app"), runtime, local, folder);
        }
        catch (Exception ex)
        {
            if (!check) MessageBox.Show("启动失败\r\n" + ex.Message, Title,
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
