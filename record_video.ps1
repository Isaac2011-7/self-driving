Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;using System.Runtime.InteropServices;
public class Win{[DllImport("user32.dll")]public static extern IntPtr GetForegroundWindow();[DllImport("user32.dll")]public static extern uint GetWindowThreadProcessId(IntPtr h,out uint p);
[DllImport("user32.dll")]public static extern bool GetWindowRect(IntPtr h,out R r);[DllImport("user32.dll")]public static extern bool SetProcessDPIAware();public struct R{public int L,T,Ri,B;}}
"@
[void][Win]::SetProcessDPIAware(); $dir="$PSScriptRoot\video"; New-Item -ItemType Directory -Force $dir | Out-Null
while(-not ($game=(Get-Process TaxiLife-Win64-Shipping -ErrorAction SilentlyContinue | Select-Object -First 1).Id)){ Start-Sleep 1 }; $n=0; $begin=Get-Date; $last=Get-Date
while(((Get-Date)-$begin).TotalSeconds -lt 3000 -and $n -lt 5200){
 $h=[Win]::GetForegroundWindow(); $o=0; [void][Win]::GetWindowThreadProcessId($h,[ref]$o)
 if($o -eq $game){ $last=Get-Date; $r=New-Object Win+R; [void][Win]::GetWindowRect($h,[ref]$r); $w=$r.Ri-$r.L; $t=$r.B-$r.T
  if($w -gt 200){ try{ $b=New-Object Drawing.Bitmap $w,$t; $g=[Drawing.Graphics]::FromImage($b); $g.CopyFromScreen($r.L,$r.T,0,0,$b.Size)
   $s=New-Object Drawing.Bitmap $b,([int]960),([int](960*$t/$w)); $s.Save("$dir\f_$((Get-Date).ToString('HHmmss_ff')).jpg",[Drawing.Imaging.ImageFormat]::Jpeg); $n++; $g.Dispose();$b.Dispose();$s.Dispose() }catch{ } }
  Start-Sleep -Milliseconds 180 }
 else { if($n -gt 40 -and ((Get-Date)-$last).TotalSeconds -gt 12){ break }; Start-Sleep -Milliseconds 300 } }
"frames $n from $begin to $(Get-Date)"