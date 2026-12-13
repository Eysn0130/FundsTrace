# Isolated hosted runner and the verified test app's own Windows Open dialog only.
param([int]$OwnerProcess, [string]$VerifiedFile)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $env:RUNNER_TEMP 'FTModelTest\FundsTrace.exe'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_ACTIONS -ne 'true' -or (Get-Process -Id $OwnerProcess).Path -ne $exe -or
    -not (Test-Path -LiteralPath $VerifiedFile -PathType Leaf) -or [IO.Path]::GetExtension($VerifiedFile) -ne '.gguf') {
    throw 'Test runner, owned application and test file required'
}
Add-Type @'
using System;
using System.Text;
using System.Runtime.InteropServices;
using System.Collections.Generic;
public static class FundsModelDialog {
  delegate bool Each(IntPtr h,IntPtr p);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each cb,IntPtr p);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr w,Each cb,IntPtr p);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w,out uint pid);
  [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr w);
  [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr w);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
  [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr w);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr w,StringBuilder text,int n);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr w,StringBuilder text,int n);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr w,uint m,IntPtr wp,string text,uint flags,uint ms,out IntPtr result);
  [DllImport("user32.dll")] static extern bool PostMessage(IntPtr w,uint m,IntPtr wp,IntPtr lp);
  static string Kind(IntPtr w) { var b=new StringBuilder(128); GetClassName(w,b,b.Capacity);return b.ToString(); }
  static bool Owns(IntPtr w,uint pid) {uint actual;GetWindowThreadProcessId(w,out actual);return actual==pid;}
  public static string Choose(uint pid,string file) {
    var dialogs=new List<IntPtr>();
    EnumWindows((h,p)=>{
      if (Owns(h,pid) && IsWindowVisible(h) && Kind(h)=="#32770") dialogs.Add(h);
      return true;
    },IntPtr.Zero);
    if(dialogs.Count!=1) return "owned visible dialog count "+dialogs.Count;
    var dialog=dialogs[0]; var label=new StringBuilder(200); GetWindowText(dialog,label,label.Capacity);
    if(label.ToString()!="离线导入模型") return "different caption";
    var editors=new List<IntPtr>();IntPtr ok=IntPtr.Zero;
    string labels="";
    EnumChildWindows(dialog,(h,p)=>{
       if (!Owns(h,pid)|| !IsWindowVisible(h))return true;
       var kind=Kind(h);var id=GetDlgCtrlID(h);
       if(kind=="Button" && id==1)ok=h;
       if(kind=="Edit"){
         int parent=GetDlgCtrlID(GetParent(h));
         labels+=" "+id+"/"+parent;
         if(id==1148||parent==1148||id==1001)editors.Add(h);
       }
       return true;
    },IntPtr.Zero);
    if(editors.Count!=1||ok==IntPtr.Zero) return "expected file control:"+labels+" confirm="+(ok!=IntPtr.Zero);
    IntPtr written;
    if(SendMessageTimeout(editors[0],0x000C,IntPtr.Zero,file,2,3000,out written)==IntPtr.Zero||written==IntPtr.Zero)return "not written";
    if(!IsWindowEnabled(ok))return "confirm unavailable";
    return PostMessage(ok,0x00F5,IntPtr.Zero,IntPtr.Zero)?"selected":"click failed";
  }
}
'@
$end = [datetime]::UtcNow.AddSeconds(40)
$last = ''
while ([datetime]::UtcNow -lt $end) {
    $state = [FundsModelDialog]::Choose([uint32]$OwnerProcess,$VerifiedFile)
    if ($state -ne $last) { Write-Output "FTQA picker $state"; $last=$state }
    if ($state -eq 'selected') { exit 0 }
    Start-Sleep -Milliseconds 300
}
throw 'Owned file dialog was unavailable'
