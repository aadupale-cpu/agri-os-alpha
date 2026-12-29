param(
  [string]$ApkPath = "frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk"
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path $ApkPath)) {
  Write-Error "APK not found at $ApkPath"
  exit 1
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path $ApkPath))
try {
  $entries = $zip.Entries | ForEach-Object { $_.FullName }
  if ($entries -notcontains "assets/public/index.html") { throw "Missing assets/public/index.html" }
  if (-not ($entries | Where-Object { $_ -like "assets/public/assets/*.js" })) { throw "Missing bundled JS assets" }
  if ($entries -notcontains "assets/public/basemaps/style.json") { throw "Missing offline basemaps/style.json" }
  if (-not ($entries | Where-Object { $_ -like "assets/public/models/*.glb" })) { throw "Missing bundled 3D .glb models" }

  $idxEntry = $zip.GetEntry("assets/public/index.html")
  $reader = New-Object System.IO.StreamReader($idxEntry.Open())
  $html = $reader.ReadToEnd()
  $reader.Close()
  if ($html -match 'https?://') { throw "External URL detected in assets/public/index.html" }
} finally {
  $zip.Dispose()
}

$manifest = Get-Content "frontend/android/app/src/main/AndroidManifest.xml" -Raw
if ($manifest -notmatch 'android:screenOrientation="sensor"') { throw "Missing screenOrientation=sensor" }
if ($manifest -notmatch 'orientation\|keyboardHidden\|keyboard\|screenSize\|smallestScreenSize') { throw "Missing required configChanges" }

$apksignerCmd = Get-Command apksigner -ErrorAction SilentlyContinue
$apksignerPath = $null
if ($apksignerCmd) {
  $apksignerPath = $apksignerCmd.Source
} elseif ($env:ANDROID_HOME) {
  $found = Get-ChildItem "$env:ANDROID_HOME\build-tools" -Recurse -Filter "apksigner.bat" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($found) { $apksignerPath = $found.FullName }
}
if ($apksignerPath) {
  & $apksignerPath verify --verbose $ApkPath
  if ($LASTEXITCODE -ne 0) { throw "apksigner verify failed" }
} else {
  Write-Warning "apksigner not found on PATH"
  exit 1
}

Write-Output "SUCCESS: $ApkPath verified (bundled offline assets, orientation flags, valid APK signature)."
