using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;
class Installer {
    [STAThread] static int Main(string[] args) {
        try {
            bool validate=Array.IndexOf(args,"--validate")>=0;
            string dir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"DahengFourCameraRecorder");
            if(validate) dir=Path.Combine(Path.GetTempPath(),"DahengInstallerValidation_"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            using(Stream stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using(ZipArchive zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
                foreach(ZipArchiveEntry entry in zip.Entries) {
                    string file=Path.GetFullPath(Path.Combine(dir,entry.FullName));
                    if(!file.StartsWith(Path.GetFullPath(dir)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)) throw new Exception("Invalid archive path");
                    if(entry.FullName.EndsWith("/")) {Directory.CreateDirectory(file);continue;}
                    // Keep user configuration and calibrated gains when reinstalling.
                    if((entry.Name=="config.json"||entry.Name=="camera_brightness_profile.json")&&File.Exists(file)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    entry.ExtractToFile(file,true);
                }
            }
            ProcessStartInfo info=new ProcessStartInfo("powershell.exe");
            info.Arguments="-NoProfile -ExecutionPolicy Bypass -File \""+Path.Combine(dir,"setup.ps1")+"\""+(validate?" -ValidateOnly":"");
            info.WorkingDirectory=dir;info.UseShellExecute=false;
            Process p=Process.Start(info);p.WaitForExit();return p.ExitCode;
        } catch(Exception e) {MessageBox.Show(e.Message,"Daheng installation failed");return 1;}
    }
}
