// C# 5 only: Windows PowerShell 5.1 compiles this.
using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace TryHackX.Setup
{
    /// <summary>Runs one child process and queues its output line by line; PowerShell's own handlers cannot run on a thread without a runspace. The order between the two streams is not guaranteed.</summary>
    public sealed class ProcessRunner : IDisposable
    {
        private readonly ConcurrentQueue<string> lines = new ConcurrentQueue<string>();
        private Process process;
        private int openStreams;

        public ConcurrentQueue<string> Lines { get { return lines; } }

        /// <summary>The last line written as an error. The two streams are read side by side, so the last of Lines may be any.</summary>
        public string LastError { get; private set; }

        [DllImport("kernel32.dll")]
        private static extern uint GetOEMCP();

        /// <summary>The code page a console program without a window writes in: it follows the system locale.</summary>
        public static Encoding OemEncoding
        {
            get
            {
                try { return Encoding.GetEncoding((int) GetOEMCP()); }
                catch (Exception) { return Encoding.GetEncoding(CultureInfo.CurrentCulture.TextInfo.OEMCodePage); }
            }
        }

        public void Start(string file, string arguments, string workingDirectory, IDictionary environment,
            byte[] standardInput, bool oemOutput)
        {
            ProcessStartInfo info = new ProcessStartInfo(file, arguments ?? "");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            info.RedirectStandardInput = true;
            Encoding encoding = oemOutput ? OemEncoding : new UTF8Encoding(false);
            info.StandardOutputEncoding = encoding;
            info.StandardErrorEncoding = encoding;
            if (!string.IsNullOrEmpty(workingDirectory))
            {
                info.WorkingDirectory = workingDirectory;
            }
            if (environment != null)
            {
                foreach (DictionaryEntry entry in environment)
                {
                    info.EnvironmentVariables[Convert.ToString(entry.Key)] = Convert.ToString(entry.Value);
                }
            }
            process = new Process();
            process.StartInfo = info;
            process.OutputDataReceived += OnData;
            process.ErrorDataReceived += OnError;
            openStreams = 2;
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            try
            {
                if (standardInput != null && standardInput.Length > 0)
                {
                    // Bytes, because the writer of .NET would re-encode a password in the console code page.
                    process.StandardInput.BaseStream.Write(standardInput, 0, standardInput.Length);
                    process.StandardInput.BaseStream.Flush();
                }
                process.StandardInput.Close();
            }
            catch (System.IO.IOException)
            {
                // The child closed its input before reading it; its exit code will say why.
            }
        }

        private void OnError(object sender, DataReceivedEventArgs e)
        {
            if (!string.IsNullOrWhiteSpace(e.Data))
            {
                LastError = e.Data;
            }
            OnData(sender, e);
        }

        private void OnData(object sender, DataReceivedEventArgs e)
        {
            if (e.Data == null)
            {
                Interlocked.Decrement(ref openStreams);
            }
            else
            {
                lines.Enqueue(e.Data);
            }
        }

        /// <summary>True once the process has ended and both streams have been read to their end.</summary>
        public bool Finished
        {
            get { return process != null && process.HasExited && Volatile.Read(ref openStreams) <= 0; }
        }

        public int ExitCode { get { return process.ExitCode; } }

        public void Kill()
        {
            try
            {
                if (process != null && !process.HasExited)
                {
                    // The whole tree: Process.Kill leaves what the child started running.
                    try
                    {
                        var info = new ProcessStartInfo(System.IO.Path.Combine(Environment.SystemDirectory, "taskkill.exe"),
                            "/T /F /PID " + process.Id.ToString(CultureInfo.InvariantCulture));
                        info.CreateNoWindow = true;
                        info.UseShellExecute = false;
                        using (var taskkill = Process.Start(info))
                        {
                            if (taskkill != null) taskkill.WaitForExit(10000);
                        }
                    }
                    catch (System.ComponentModel.Win32Exception) { }
                    if (!process.HasExited)
                    {
                        process.Kill();
                    }
                }
            }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
        }

        public void Dispose()
        {
            if (process != null)
            {
                process.Dispose();
                process = null;
            }
        }
    }

    public static class NativeMethods
    {
        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        private static extern IntPtr GetDC(IntPtr window);

        [DllImport("user32.dll")]
        private static extern int ReleaseDC(IntPtr window, IntPtr dc);

        [DllImport("gdi32.dll")]
        private static extern int GetDeviceCaps(IntPtr dc, int index);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetConsoleWindow();

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr window, int command);

        /// <summary>Horizontal dots per inch of the primary display (96 = 100 %).</summary>
        public static int ScreenDpi()
        {
            IntPtr dc = GetDC(IntPtr.Zero);
            try { return GetDeviceCaps(dc, 88); }
            finally { ReleaseDC(IntPtr.Zero, dc); }
        }

        public static void ShowConsole(bool visible)
        {
            IntPtr console = GetConsoleWindow();
            if (console != IntPtr.Zero)
            {
                ShowWindow(console, visible ? 5 : 0);
            }
        }
    }
}
