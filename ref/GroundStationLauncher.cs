// Native Windows launcher. Keep next to main.py after compiling; no embedded Python.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class GroundStationLauncher
{
    private static readonly object LogLock = new object();
    private static string Root;
    private static string LogPath;

    private static string FindPython()
    {
        string overrideFile = Path.Combine(Root, "launcher_python.txt");
        if (File.Exists(overrideFile))
        {
            string configured = File.ReadAllText(overrideFile, Encoding.UTF8).Trim().Trim('"');
            if (!File.Exists(configured))
                throw new FileNotFoundException("launcher_python.txt中的Python路径不存在", configured);
            return configured;
        }
        string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string[] candidates = {
            @"D:\Programs\anaconda\envs\agentscope\python.exe",
            Path.Combine(profile, @"anaconda3\envs\agentscope\python.exe"),
            Path.Combine(profile, @"miniconda3\envs\agentscope\python.exe")
        };
        foreach (string candidate in candidates)
            if (File.Exists(candidate)) return candidate;
        string prefix = Environment.GetEnvironmentVariable("CONDA_PREFIX");
        if (!String.IsNullOrEmpty(prefix) &&
            String.Equals(Path.GetFileName(prefix), "agentscope", StringComparison.OrdinalIgnoreCase) &&
            File.Exists(Path.Combine(prefix, "python.exe")))
            return Path.Combine(prefix, "python.exe");
        throw new FileNotFoundException("未找到agentscope环境。请在launcher_python.txt中填写python.exe的完整路径。");
    }

    private static void Log(string message)
    {
        if (message == null) return;
        lock (LogLock)
        {
            if (File.Exists(LogPath) && new FileInfo(LogPath).Length > 2 * 1024 * 1024)
            {
                string previous = LogPath + ".1";
                if (File.Exists(previous)) File.Delete(previous);
                File.Move(LogPath, previous);
            }
            File.AppendAllText(LogPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") +
                               message + Environment.NewLine, new UTF8Encoding(false));
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Root = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            Directory.CreateDirectory(Path.Combine(Root, "saved_data", "logs"));
            LogPath = Path.Combine(Root, "saved_data", "logs", "groundstation_launcher.log");
            string main = Path.Combine(Root, "main.py");
            if (!File.Exists(main)) throw new FileNotFoundException("请把GroundStation.exe放在main.py同一目录，不要单独移动EXE。");
            string python = FindPython();
            string env = Path.GetDirectoryName(python);
            Log("Python=" + python + "; WorkingDirectory=" + Root);
            if (args.Length == 1 && args[0] == "--check")
            {
                File.WriteAllText(Path.Combine(Root, "saved_data", "logs", "launcher_check.txt"),
                                  "Python=" + python + "\nWorkingDirectory=" + Root + "\nMain=" + main,
                                  new UTF8Encoding(false));
                return 0;
            }
            var start = new ProcessStartInfo(python, "\"" + main + "\"");
            start.WorkingDirectory = Root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            start.StandardOutputEncoding = new UTF8Encoding(false);
            start.StandardErrorEncoding = new UTF8Encoding(false);
            start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            start.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            start.EnvironmentVariables["PATH"] = env + ";" + Path.Combine(env, "Library", "bin") +
                                                ";" + Path.Combine(env, "Scripts") + ";" +
                                                start.EnvironmentVariables["PATH"];
            using (var process = new Process())
            {
                process.StartInfo = start;
                process.OutputDataReceived += (sender, item) => Log(item.Data);
                process.ErrorDataReceived += (sender, item) => Log(item.Data);
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                process.WaitForExit();
                Log("Exited=" + process.ExitCode);
                if (process.ExitCode != 0)
                    MessageBox.Show("地面站启动或运行失败，请查看日志：\n" + LogPath,
                                    "地面站", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "地面站启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
