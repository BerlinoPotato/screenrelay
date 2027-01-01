using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: AssemblyTitle("Screen Relay")]
[assembly: AssemblyProduct("Screen Relay")]
[assembly: AssemblyVersion("0.4.1.0")]
[assembly: AssemblyFileVersion("0.4.1.0")]

internal static class Launcher
{
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetDefaultDllDirectories(uint flags);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr AddDllDirectory(string directory);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string file, IntPtr reserved, uint flags);
    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, ExactSpelling = true)]
    private static extern IntPtr GetProcAddress(IntPtr module, string name);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int PythonMain(int argc, IntPtr argv);

    // Host the GUI in this process so the Windows task and the window have one lifetime.
    [STAThread]
    private static int Main()
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string runtime = Path.Combine(root, "runtime");
            string pyside = Path.Combine(runtime, "packages", "PySide6");
            Directory.SetCurrentDirectory(root);
            SetDefaultDllDirectories(0x1000);
            foreach (string directory in new[] {runtime, Path.Combine(runtime, "DLLs"), pyside,
                                                Path.Combine(runtime, "packages", "shiboken6")})
            {
                if (AddDllDirectory(directory) == IntPtr.Zero)
                    throw new IOException("The runtime directory is missing.");
            }
            Environment.SetEnvironmentVariable("QT_PLUGIN_PATH", Path.Combine(pyside, "plugins"));
            Environment.SetEnvironmentVariable("QT_QPA_PLATFORM_PLUGIN_PATH", Path.Combine(pyside, "plugins", "platforms"));
            Environment.SetEnvironmentVariable("QT_MEDIA_BACKEND", "ffmpeg");
            IntPtr lib = LoadLibraryEx(Path.Combine(runtime, "python315.dll"), IntPtr.Zero, 0x1100);
            if (lib == IntPtr.Zero) throw new IOException("The bundled Python runtime could not load.");
            IntPtr symbol = GetProcAddress(lib, "Py_Main");
            if (symbol == IntPtr.Zero) throw new IOException("The bundled Python entry point is missing.");
            var run = (PythonMain)Marshal.GetDelegateForFunctionPointer(symbol, typeof(PythonMain));
            string[] values = {Path.Combine(runtime, "pythonw.exe"), "-I", "-B", "-c",
                               "from screenrelay import main; raise SystemExit(main())"};
            IntPtr[] pointers = Array.ConvertAll(values, Marshal.StringToHGlobalUni);
            IntPtr args = Marshal.AllocHGlobal(IntPtr.Size * (values.Length + 1));
            try
            {
                Marshal.Copy(pointers, 0, args, pointers.Length);
                Marshal.WriteIntPtr(args, values.Length * IntPtr.Size, IntPtr.Zero);
                int result = run(values.Length, args);
                if (result != 0) throw new IOException("The desktop application could not start or closed with an error.");
                return 0;
            }
            finally
            {
                Marshal.FreeHGlobal(args);
                foreach (IntPtr pointer in pointers) Marshal.FreeHGlobal(pointer);
            }
        }
        catch (Exception ex)
        {
            if (Environment.GetEnvironmentVariable("QT_QPA_PLATFORM") != "offscreen")
                MessageBox.Show(ex.Message + "\n\nExtract the complete Screen Relay folder and run the launcher again.",
                                "Screen Relay", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
