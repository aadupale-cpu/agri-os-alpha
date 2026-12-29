# Launch Offline-First Agricultural OS as a native desktop WebView window
param(
  [string]$Url = "http://127.0.0.1:5173",
  [int]$Width = 1280,
  [int]$Height = 820
)

$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$chrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"

if (Test-Path $edge) {
  Start-Process $edge -ArgumentList "--app=$Url", "--window-size=$Width,$Height"
} elseif (Test-Path $chrome) {
  Start-Process $chrome -ArgumentList "--app=$Url", "--window-size=$Width,$Height"
} else {
  Start-Process $Url
}
