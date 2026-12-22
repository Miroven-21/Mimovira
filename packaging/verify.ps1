# For a clean, disposable Windows x64 runner only.
param([Parameter(Mandatory=$true)][string]$Folder)
$ErrorActionPreference = "Stop"
$folderPath = (Resolve-Path -LiteralPath $Folder).Path
$installed = Join-Path $env:LOCALAPPDATA "Programs\Mimovira"
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Mimovira"
if ($env:GITHUB_ACTIONS -ne 'true' -or (Test-Path $installed) -or (Test-Path $key)) {
    throw "Use a clean GitHub-hosted Windows runner."
}
$work = Join-Path $env:RUNNER_TEMP ("Mimovira test " + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
$portable = Join-Path $work "Mimovira"
$prefix = "Mimovira-0.1.0"
$zip = Join-Path $folderPath "$prefix-Portable-x64.zip"
$setup = Join-Path $folderPath "$prefix-Setup-x64.exe"
$checks = Get-Content -LiteralPath (Join-Path $folderPath "SHA256SUMS.txt")
foreach ($file in @($zip, $setup)) {
    $digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLowerInvariant()
    if ("$digest  $(Split-Path $file -Leaf)" -notin $checks) { throw "Checksum mismatch for $file" }
}
function Invoke-Checked([string]$Program, [string]$Options) {
    $p = Start-Process -FilePath $Program -ArgumentList $Options -WorkingDirectory $work -PassThru
    if (!$p.WaitForExit(90000)) { $p.Kill(); throw "Timeout running $Program" }
    if ($p.ExitCode -ne 0) { throw "$Program exited with code $($p.ExitCode)" }
}
function Test-Desktop([string]$Root, [string]$Label) {
    $report = Join-Path $work "$Label.json"
    Invoke-Checked (Join-Path $Root "Mimovira.exe") ('--smoke-test --report "' + $report + '"')
    $result = Get-Content -Raw -LiteralPath $report | ConvertFrom-Json
    if (!$result.success -or $result.version -ne "0.1.0" -or $result.meters -ne 9) { throw "Unexpected $Label UI" }
    if (!(Test-Path (Join-Path $Root "data\settings.json"))) { throw "$Label settings missing" }
    Write-Host "$Label GUI passed"
}
Expand-Archive -LiteralPath $zip -DestinationPath $work
Test-Desktop $portable 'Portable'
Invoke-Checked $setup '/S'
Test-Desktop $installed 'Installed'
$settings = Join-Path $installed 'data\settings.json'
$hash = (Get-FileHash -LiteralPath $settings).Hash
Invoke-Checked $setup '/S'
if ((Get-FileHash -LiteralPath $settings).Hash -ne $hash) { throw "Reinstall changed settings" }
Invoke-Checked (Join-Path $installed 'Uninstall.exe') '/S'
for ($i=0; $i -lt 45 -and (Test-Path $key); $i++) { Start-Sleep -Seconds 1 }
if ((Test-Path $key) -or (Test-Path (Join-Path $installed "Mimovira.exe"))) { throw "Uninstall failed" }
if ((Get-FileHash -LiteralPath $settings).Hash -ne $hash) { throw "Uninstall changed settings" }
Write-Host "Setup, reinstall, uninstall and settings retention passed."
