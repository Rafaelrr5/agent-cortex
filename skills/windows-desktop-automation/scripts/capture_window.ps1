# Evidence screenshot of one window by process id.
# Usage: powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:/<skill_dir>/scripts/capture_window.ps1 -ProcessId <pid> [-Out C:/path/shot.png]
# Restores a minimized window without activating it, captures with PrintWindow
# (PW_RENDERFULLCONTENT, works when other windows cover it and for GPU-rendered apps),
# then re-minimizes. Changes nothing else.
param(
  [Parameter(Mandatory = $true)][int]$ProcessId,
  [string]$Out = (Join-Path ([IO.Path]::GetTempPath()) 'window-capture.png')
)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class CapWin {
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
  public struct RECT { public int L, T, R, B; }
}
"@
[CapWin]::SetProcessDPIAware() | Out-Null
$h = (Get-Process -Id $ProcessId -ErrorAction Stop).MainWindowHandle
if ($h -eq [IntPtr]::Zero) { throw "process $ProcessId has no main window" }
$wasMin = [CapWin]::IsIconic($h)
if ($wasMin) { [CapWin]::ShowWindow($h, 4) | Out-Null; Start-Sleep -Milliseconds 1500 }  # SW_SHOWNOACTIVATE
$r = New-Object CapWin+RECT
[CapWin]::GetWindowRect($h, [ref]$r) | Out-Null
$bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$dc = $g.GetHdc()
[CapWin]::PrintWindow($h, $dc, 2) | Out-Null
$g.ReleaseHdc($dc); $g.Dispose()
$bmp.Save($Out); $size = "$($bmp.Width)x$($bmp.Height)"; $bmp.Dispose()
if ($wasMin) { [CapWin]::ShowWindow($h, 6) | Out-Null }  # SW_MINIMIZE
"saved $Out $size"
