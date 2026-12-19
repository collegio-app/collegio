# Collegio verwijderen. Wordt gestart vanuit Instellingen > Apps in Windows.
# Je studiemateriaal (opnames, transcripten, samenvattingen) blijft bewaard, tenzij je zelf kiest het ook te verwijderen.
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName System.Windows.Forms
$map = $PSScriptRoot
$data = Join-Path $env:USERPROFILE "Studiehulp"

$ja = [System.Windows.Forms.MessageBox]::Show(
    "Collegio van deze computer verwijderen?`n`nJe studiemateriaal in $data blijft bewaard.",
    "Collegio verwijderen", "YesNo", "Question")
if ($ja -ne "Yes") { exit 0 }
$ookData = [System.Windows.Forms.MessageBox]::Show(
    "Wil je ook al je studiemateriaal verwijderen?`n`nDat zijn je opnames, transcripten, samenvattingen en instellingen in $data. Dit kan niet ongedaan worden gemaakt.",
    "Ook je studiemateriaal?", "YesNo", "Warning", "Button2")

# Collegio afsluiten
try { Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/api/afsluiten" -TimeoutSec 3 | Out-Null; Start-Sleep 2 } catch {}
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($map, [StringComparison]::OrdinalIgnoreCase) } |
    Stop-Process -Force -ErrorAction SilentlyContinue

# Snelkoppelingen, automatisch opstarten en de collegio://-links
foreach ($m in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Startup"))) {
    Remove-Item -LiteralPath (Join-Path $m "Collegio.lnk") -ErrorAction SilentlyContinue
}
Remove-Item -Path "HKCU:\Software\Classes\collegio" -Recurse -ErrorAction SilentlyContinue
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Collegio" -Recurse -ErrorAction SilentlyContinue

# Koppeling uit Claude Desktop halen (met een reservekopie van de instellingen)
$cfg = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
if (Test-Path $cfg) {
    try {
        $j = Get-Content $cfg -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.mcpServers -and $j.mcpServers.PSObject.Properties["studiehulp"]) {
            Copy-Item $cfg "$cfg.voor-collegio-verwijderen" -Force
            $j.mcpServers.PSObject.Properties.Remove("studiehulp")
            [IO.File]::WriteAllText($cfg, ($j | ConvertTo-Json -Depth 32), (New-Object Text.UTF8Encoding $false))
        }
    } catch {}
}

if ($ookData -eq "Yes" -and (Test-Path $data)) { Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue }

# De programmamap zelf: alleen als Collegio-Setup hem heeft gemaakt (herkenbaar aan .collegio-installatie).
# Een map die je zelf hebt uitgepakt, bijvoorbeeld met eigen bestanden erin, blijft staan.
$slot = "Collegio is verwijderd."
if ($map -and $map.Length -gt 10 -and (Test-Path (Join-Path $map ".collegio-installatie"))) {
    Start-Process -WindowStyle Hidden cmd.exe -ArgumentList "/c timeout /t 3 /nobreak >nul & rd /s /q `"$map`""
} else {
    $slot += "`n`nDe programmamap $map is niet automatisch verwijderd, omdat je hem zelf hebt neergezet. Je kunt hem zelf weggooien."
}
if ($ookData -ne "Yes") { $slot += "`n`nJe studiemateriaal staat nog in $data." }
[System.Windows.Forms.MessageBox]::Show($slot, "Collegio verwijderen", "OK", "Information") | Out-Null
