# Collegio installeren of bijwerken op Windows 10/11, met een eenvoudig venster.
# Wordt gestart door Collegio-Setup.exe (met -Zip) of door Installeren.bat (vanuit een uitgepakte map).
# Geen beheerdersrechten nodig: alles komt in je eigen gebruikersprofiel.
param(
    [string]$Zip = "",                                                   # pakket met de programmabestanden (Setup.exe)
    [string]$Doel = "",                                                  # waar Collegio komt; leeg = de map van dit script
    [switch]$Stil                                                        # zonder venster (voor testen)
)
$ErrorActionPreference = "Stop"
$PY_VERSIE = "3.13.17"   # laatste 3.13 met een Windows-installatieprogramma
$PY_URLS = @("https://www.python.org/ftp/python/$PY_VERSIE/python-$PY_VERSIE-amd64.exe",
             "https://www.python.org/ftp/python/3.13.16/python-3.13.16-amd64.exe")

if (-not $Doel) { if ($Zip) { $Doel = Join-Path $env:LOCALAPPDATA "Programs\Collegio" } else { $Doel = $PSScriptRoot } }
$Log = Join-Path $env:TEMP "collegio-installatie.log"
"Collegio installeren $(Get-Date)" | Out-File $Log -Encoding utf8

# ------------------------------------------------------------------ venster
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$f = New-Object System.Windows.Forms.Form
$f.Text = "Collegio installeren"; $f.Width = 520; $f.Height = 310; $f.StartPosition = "CenterScreen"
$f.FormBorderStyle = "FixedDialog"; $f.MaximizeBox = $false; $f.BackColor = [System.Drawing.Color]::White
$f.Font = New-Object System.Drawing.Font("Segoe UI", 10)
$titel = New-Object System.Windows.Forms.Label
$titel.Text = "Collegio wordt geïnstalleerd"; $titel.Font = New-Object System.Drawing.Font("Segoe UI", 14)
$titel.Location = New-Object System.Drawing.Point(24, 20); $titel.Size = New-Object System.Drawing.Size(460, 32); $f.Controls.Add($titel)
$stap = New-Object System.Windows.Forms.Label
$stap.Text = "Even voorbereiden…"; $stap.Location = New-Object System.Drawing.Point(24, 64); $stap.Size = New-Object System.Drawing.Size(460, 24); $f.Controls.Add($stap)
$balk = New-Object System.Windows.Forms.ProgressBar
$balk.Location = New-Object System.Drawing.Point(24, 96); $balk.Size = New-Object System.Drawing.Size(456, 18); $balk.Maximum = 7; $f.Controls.Add($balk)
$uitleg = New-Object System.Windows.Forms.Label
$uitleg.Text = "Dit duurt meestal 5 tot 15 minuten. Je computer moet verbonden zijn met internet. Je hoeft niets te doen."
$uitleg.ForeColor = [System.Drawing.Color]::DimGray; $uitleg.Location = New-Object System.Drawing.Point(24, 126); $uitleg.Size = New-Object System.Drawing.Size(460, 58); $f.Controls.Add($uitleg)
$knop = New-Object System.Windows.Forms.Button
$knop.Text = "Collegio openen"; $knop.Location = New-Object System.Drawing.Point(330, 200); $knop.Size = New-Object System.Drawing.Size(150, 36); $knop.Visible = $false; $f.Controls.Add($knop)
$knop2 = New-Object System.Windows.Forms.Button
$knop2.Text = "Sluiten"; $knop2.Location = New-Object System.Drawing.Point(220, 200); $knop2.Size = New-Object System.Drawing.Size(100, 36); $knop2.Visible = $false; $f.Controls.Add($knop2)
$knop2.Add_Click({ $f.Close() })
if (-not $Stil) { $f.Show(); [System.Windows.Forms.Application]::DoEvents() }

function Meld($tekst, $nr) {
    $stap.Text = $tekst; if ($nr -ge 0) { $balk.Value = [Math]::Min($nr, $balk.Maximum) }
    "== $tekst" | Out-File $Log -Append -Encoding utf8
    [System.Windows.Forms.Application]::DoEvents()
}
function Wacht($proces) {   # venster blijft reageren terwijl iets lang duurt
    while (-not $proces.HasExited) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 150 }
    return $proces.ExitCode
}
function Draai($exe, $argumenten) {   # zonder zwart venster; uitvoer gaat naar het logbestand
    $si = New-Object System.Diagnostics.ProcessStartInfo
    $si.FileName = Join-Path $env:SystemRoot "System32\cmd.exe"
    $si.Arguments = "/d /c `"`"$exe`" $argumenten >> `"$Log`" 2>&1`""
    $si.UseShellExecute = $false; $si.CreateNoWindow = $true
    $si.WorkingDirectory = (Get-Location).ProviderPath   # anders draait alles in de tijdelijke map van de installer
    return (Wacht ([System.Diagnostics.Process]::Start($si)))
}
function Fout($tekst) {
    "FOUT: $tekst" | Out-File $Log -Append -Encoding utf8
    $titel.Text = "Installeren is niet gelukt"; $stap.Text = $tekst
    $uitleg.Text = "Probeer het nog een keer. Lukt het niet, stuur dan het bestand collegio-installatie.log mee (het opent zo)."
    $knop2.Visible = $true
    if (-not $Stil) { Start-Process notepad.exe $Log; while ($f.Visible) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 } }
    exit 1
}

# ------------------------------------------------------------------ eerst akkoord
if (-not $Stil) {
    $titel.Text = "Collegio installeren"
    $stap.Text = "Collegio is gratis en blijft op je eigen computer."
    $uitleg.Text = "Door te installeren ga je akkoord met de voorwaarden en heb je de privacyverklaring gelezen. Installeren duurt meestal 5 tot 15 minuten en je computer moet verbonden zijn met internet."
    $balk.Visible = $false
    $links = New-Object System.Windows.Forms.LinkLabel
    $links.Text = "Voorwaarden lezen   ·   Privacyverklaring lezen"
    $links.Location = New-Object System.Drawing.Point(24, 184); $links.Size = New-Object System.Drawing.Size(460, 22)
    [void]$links.Links.Clear()
    [void]$links.Links.Add(0, 17, "https://github.com/collegio-app/collegio-plugins/blob/main/VOORWAARDEN.md")
    [void]$links.Links.Add(24, 23, "https://github.com/collegio-app/collegio-plugins/blob/main/PRIVACY.md")
    $links.Add_LinkClicked({ param($bron, $e) Start-Process $e.Link.LinkData })
    $f.Controls.Add($links)
    $start = New-Object System.Windows.Forms.Button
    $start.Text = "Akkoord, installeren"; $start.Location = New-Object System.Drawing.Point(310, 210); $start.Size = New-Object System.Drawing.Size(170, 36)
    $af = New-Object System.Windows.Forms.Button
    $af.Text = "Annuleren"; $af.Location = New-Object System.Drawing.Point(200, 210); $af.Size = New-Object System.Drawing.Size(100, 36)
    $script:gekozen = ""
    $start.Add_Click({ $script:gekozen = "ja" }); $af.Add_Click({ $script:gekozen = "nee" })
    $f.Controls.Add($start); $f.Controls.Add($af); $f.AcceptButton = $start
    while ($f.Visible -and -not $script:gekozen) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 }
    if ($script:gekozen -ne "ja") { $f.Close(); exit 0 }
    $f.Controls.Remove($start); $f.Controls.Remove($af); $f.Controls.Remove($links)
    $titel.Text = "Collegio wordt geïnstalleerd"; $balk.Visible = $true
    $uitleg.Text = "Dit duurt meestal 5 tot 15 minuten. Je hoeft niets te doen; je kunt intussen iets anders doen."
    "Akkoord met voorwaarden versie 1.0" | Out-File $Log -Append -Encoding utf8
}

try {
    # 1. Programmabestanden neerzetten (bij bijwerken blijven je instellingen en je studiemateriaal staan)
    if ($Zip) {
        Meld "Programmabestanden neerzetten…" 0
        try { Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/api/afsluiten" -TimeoutSec 3 | Out-Null; Start-Sleep 2 } catch {}
        New-Item -ItemType Directory -Force -Path $Doel | Out-Null
        $tmp = Join-Path $env:TEMP ("collegio-uitpakken-" + [guid]::NewGuid().ToString("N"))
        Expand-Archive -LiteralPath $Zip -DestinationPath $tmp -Force
        $bron = $tmp; $sub = Get-ChildItem $tmp -Directory | Select-Object -First 1
        if ((Get-ChildItem $tmp).Count -eq 1 -and $sub) { $bron = $sub.FullName }
        Copy-Item -Path (Join-Path $bron "*") -Destination $Doel -Recurse -Force
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        "Gemaakt door Collegio-Setup. Verwijderen.ps1 mag deze map daarom weggooien." | Out-File (Join-Path $Doel ".collegio-installatie") -Encoding utf8
    }
    Set-Location $Doel
    [Environment]::CurrentDirectory = $Doel   # ook voor programma's die we hierna starten

    # 2. Python zoeken, anders zelf (alleen voor deze gebruiker) installeren
    Meld "Python zoeken…" 1
    $py = $null
    foreach ($v in @("3.13", "3.12", "3.11")) {
        try { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { $py = (& py "-$v" -c "import sys; print(sys.executable)").Trim(); break } } catch {}
    }
    if (-not $py) {
        foreach ($k in @("Python313", "Python312", "Python311")) {
            $kand = Join-Path $env:LOCALAPPDATA "Programs\Python\$k\python.exe"
            if (Test-Path $kand) { $py = $kand; break }
        }
    }
    if (-not $py) {
        Meld "Python downloaden (ongeveer 30 MB)…" 1
        $pyInst = Join-Path $env:TEMP "python-$PY_VERSIE-amd64.exe"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $gelukt = $false
        foreach ($u in $PY_URLS) {
            try { (New-Object Net.WebClient).DownloadFile($u, $pyInst); $gelukt = $true; break } catch { "Download mislukt: $u $_" | Out-File $Log -Append -Encoding utf8 }
        }
        if (-not $gelukt) { Fout "Python kon niet worden gedownload. Controleer je internetverbinding." }
        $sig = Get-AuthenticodeSignature $pyInst
        if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notlike "*Python Software Foundation*") {
            Remove-Item $pyInst -ErrorAction SilentlyContinue
            Fout "Het gedownloade Python-bestand is niet echt ondertekend door de Python Software Foundation. Uit veiligheid is het verwijderd."
        }
        Meld "Python installeren…" 1
        $code = Draai $pyInst "/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0 Include_doc=0 Shortcuts=0"
        Remove-Item $pyInst -ErrorAction SilentlyContinue
        $py = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
        if ($code -ne 0 -or -not (Test-Path $py)) { Fout "Python installeren is niet gelukt (code $code)." }
    }
    "Python: $py" | Out-File $Log -Append -Encoding utf8

    # 3. Eigen omgeving voor Collegio
    Meld "Werkruimte voor Collegio maken…" 2
    $vpy = Join-Path $Doel ".venv\Scripts\python.exe"
    if (-not (Test-Path $vpy)) {
        $code = Draai $py "-m venv `"$(Join-Path $Doel '.venv')`""
        if ($code -ne 0 -or -not (Test-Path $vpy)) { Fout "De werkruimte (.venv) kon niet worden gemaakt (code $code)." }
    }
    Draai $vpy "-m pip install --upgrade pip --quiet" | Out-Null

    # 4. Onderdelen downloaden; met NVIDIA-kaart ook de GPU-versie
    $nvidia = $false
    try { & nvidia-smi *> $null; if ($LASTEXITCODE -eq 0) { $nvidia = $true } } catch {}
    if ($nvidia) { Meld "Onderdelen downloaden, met ondersteuning voor je NVIDIA-kaart (ongeveer 1 GB)…" 3; $extra = '-e ".[gpu]"' }
    else { Meld "Onderdelen downloaden (een paar honderd MB)…" 3; $extra = '-e "."' }
    $extra = $extra.Replace('"."', "`"$Doel`"").Replace('".[gpu]"', "`"$($Doel)[gpu]`"")   # volledig pad, los van de werkmap
    if ((Draai $vpy "-m pip install $extra --quiet --disable-pip-version-check") -ne 0) {
        Fout "Het installeren van de onderdelen is niet gelukt. Controleer je internetverbinding; in collegio-installatie.log staat wat er misging."
    }

    # 5. Mappen, starter, snelkoppelingen en de koppeling met Claude Desktop
    Meld "Collegio inrichten…" 5
    $sh = Join-Path $Doel ".venv\Scripts\studiehulp.exe"
    $starter = Join-Path $Doel "studiehulp\bin\Collegio.exe"
    if (Test-Path $starter) { Copy-Item $starter (Join-Path $Doel ".venv\Scripts\Collegio.exe") -Force }
    Draai $sh "init" | Out-Null
    Draai $sh "snelkoppeling" | Out-Null
    if (Test-Path (Join-Path $env:APPDATA "Claude")) { Draai $sh "claude" | Out-Null }

    # 6. Zichtbaar onder Instellingen > Apps, zodat je Collegio daar ook kunt verwijderen
    Meld "Afronden…" 6
    $sleutel = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Collegio"
    New-Item -Path $sleutel -Force | Out-Null
    $versie = (Select-String -Path (Join-Path $Doel "pyproject.toml") -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
    $waarden = @{ DisplayName = "Collegio"; DisplayVersion = $versie; Publisher = "Collegio"; InstallLocation = $Doel;
                  DisplayIcon = (Join-Path $Doel "studiehulp\static\logo.ico");
                  UninstallString = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $Doel 'Verwijderen.ps1')`"";
                  URLInfoAbout = "https://github.com/collegio-app/collegio" }
    foreach ($k in $waarden.Keys) { New-ItemProperty -Path $sleutel -Name $k -Value $waarden[$k] -PropertyType String -Force | Out-Null }
    foreach ($k in @("NoModify", "NoRepair")) { New-ItemProperty -Path $sleutel -Name $k -Value 1 -PropertyType DWord -Force | Out-Null }

    Meld "Klaar" 7
} catch {
    Fout ("Er ging iets mis: " + $_.Exception.Message)
}

$titel.Text = "Collegio staat klaar"
$stap.Text = "Je vindt Collegio op je bureaublad en in het Startmenu."
$uitleg.Text = "Gebruik je Claude Desktop? Sluit het dan helemaal af en start het opnieuw, zodat Claude Collegio ziet."
$knop.Visible = $true; $knop2.Visible = $true
$knop.Add_Click({
    $exe = Join-Path $Doel ".venv\Scripts\Collegio.exe"
    if (-not (Test-Path $exe)) { $exe = Join-Path $Doel ".venv\Scripts\studiehulp-app.exe" }
    Start-Process $exe; $f.Close()
})
if (-not $Stil) { while ($f.Visible) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 } }
