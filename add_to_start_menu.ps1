$here = $PSScriptRoot
$link = Join-Path ([Environment]::GetFolderPath('Programs')) 'Self Driving.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$s.TargetPath = "$env:LOCALAPPDATA\Programs\Python\Python312\pythonw.exe"
$s.Arguments = '"' + (Join-Path $here 'self_driving.pyw') + '"'
$s.WorkingDirectory = $here
$s.Description = 'Opens the Self-Drive button for Taxi Life'
$s.Save()
$t = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
"LINK $(Test-Path $link) TARGET $(Test-Path $t.TargetPath) SCRIPT $(Test-Path (Join-Path $here 'self_driving.pyw'))"
for ($i = 0; $i -lt 8 -and -not $app; $i++) { Start-Sleep 1; $app = Get-StartApps | Where-Object Name -eq 'Self Driving' }
"IN SEARCH $([bool]$app)"
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" (Join-Path $here 'self_driving.pyw') --check
"CHECK CODE $LASTEXITCODE (2 = already open)"