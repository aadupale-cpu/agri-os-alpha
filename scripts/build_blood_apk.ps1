param(
  [string]$OutApk = "blood-agri\dist\agri-os-blood.apk"
)
$ErrorActionPreference = "Stop"

$repoRoot = (Get-Location).Path
$blood = "C:\Users\ASUS\.blood\bin\blood.exe"
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "C:\Users\ASUS\AppData\Local\Android\Sdk" }
$ndk = if ($env:ANDROID_NDK_HOME) { $env:ANDROID_NDK_HOME } else { "$sdk\ndk\27.1.12297006" }
$tools = "$sdk\build-tools\36.0.0"
$platform = "$sdk\platforms\android-36\android.jar"
$llvmBin = "$ndk\toolchains\llvm\prebuilt\windows-x86_64\bin"
$clang = "$llvmBin\clang.exe"
$strip = "$llvmBin\llvm-strip.exe"
$cmake = "$sdk\cmake\3.31.1\bin\cmake.exe"
$ninja = "$sdk\cmake\3.31.1\bin\ninja.exe"

$env:ANDROID_HOME = $sdk
$env:ANDROID_NDK_HOME = $ndk
$env:BLOOD_CC = $clang
$env:BLOOD_TOOLCHAIN = "local"

$buildDir = Join-Path $repoRoot "blood-agri\build"
$apkStage = Join-Path $buildDir "apk_stage"
$libDir = Join-Path $apkStage "lib\arm64-v8a"
$javaStage = Join-Path $buildDir "java_src\dev\bloodnative\tour"
$classesDir = Join-Path $buildDir "classes"
$assetsDir = Join-Path $buildDir "assets"

New-Item -ItemType Directory -Force -Path $libDir, $javaStage, $classesDir, $assetsDir, (Split-Path $OutApk -Parent) | Out-Null

Write-Output "==> 1/8 Compiling Blood Native app + blood-core (libbloodapp.so) for android-arm64"
Push-Location $repoRoot
& $blood build bn_host --release --emit cdylib --target android-arm64 -o "$libDir\libbloodapp.so"
if ($LASTEXITCODE -ne 0) { throw "blood build bn_host failed" }
Pop-Location

Write-Output "==> 2/8 Compiling Blood layout engine (liblayout.so) for android-arm64"
Push-Location (Join-Path $repoRoot "vendor\blood-native\standalone\layout")
& $blood build layout --release --rt-prefix bnl --emit cdylib --target android-arm64 -o "$libDir\liblayout.so"
if ($LASTEXITCODE -ne 0) { throw "blood build layout failed" }
Pop-Location

Write-Output "==> 3/8 Linking Blood Native JNI bridge (libbloodnative.so)"
& $clang "--target=aarch64-linux-android28" `
  "-Ivendor\blood-native\packages\blood-native\ios" `
  "-Ivendor\blood-native\standalone\layout" `
  "-O2" "-fPIC" "-shared" `
  "-Wl,-z,max-page-size=16384" `
  "vendor\blood-native\standalone\android\bridge.c" `
  "vendor\blood-native\standalone\layout\adapter.c" `
  "-Wl,--no-undefined" `
  "-L$libDir" "-lbloodapp" "-llayout" "-lm" "-llog" `
  "-o" "$libDir\libbloodnative.so"
if ($LASTEXITCODE -ne 0) { throw "clang JNI link failed" }

Write-Output "==> 4/8 Bundling native ARM64 llama.cpp JNI engine (libagrios_llama.so)"
$llamaBuild = Join-Path $buildDir "llama-arm64"
$llamaSo = Join-Path $llamaBuild "libagrios_llama.so"
if (-not (Test-Path $llamaSo)) {
  & $cmake -S (Join-Path $repoRoot "blood-agri\android-native") -B $llamaBuild -G Ninja `
    "-DCMAKE_MAKE_PROGRAM=$ninja" `
    "-DCMAKE_TOOLCHAIN_FILE=$ndk\build\cmake\android.toolchain.cmake" `
    -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-28 -DCMAKE_BUILD_TYPE=Release
  if ($LASTEXITCODE -ne 0) { throw "llama.cpp cmake configure failed" }
  & $cmake --build $llamaBuild --target agrios_llama -j 8
  if ($LASTEXITCODE -ne 0) { throw "llama.cpp ARM64 build failed" }
}
Copy-Item $llamaSo "$libDir\libagrios_llama.so" -Force
if (Test-Path $strip) {
  & $strip --strip-unneeded "$libDir\libagrios_llama.so"
  if ($LASTEXITCODE -ne 0) { throw "llvm-strip failed on libagrios_llama.so" }
}
# Bundle libc++_shared.so if dynamically referenced
$libcpp = "$ndk\toolchains\llvm\prebuilt\windows-x86_64\sysroot\usr\lib\aarch64-linux-android\libc++_shared.so"
if (Test-Path $libcpp) {
  Copy-Item $libcpp "$libDir\libc++_shared.so" -Force
}

Write-Output "==> 5/8 Fetching ZXing Core 3.5.3 (for native QR scanning)"
$zxingJar = Join-Path $buildDir "zxing.jar"
if (-not (Test-Path $zxingJar)) {
  curl.exe -fsSL -o $zxingJar "https://repo1.maven.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar"
  if ($LASTEXITCODE -ne 0) { throw "ZXing download failed" }
}
Copy-Item "vendor\blood-native\standalone\android\ZXing-LICENSE.txt" "$assetsDir\ZXing-LICENSE.txt" -Force

Write-Output "==> 6/8 Generating AndroidManifest.xml (sensor rotation + configChanges + cleartext LAN)"
$manifestSrc = Get-Content "vendor\blood-native\standalone\android\AndroidManifest.xml" -Raw
$manifestOut = $manifestSrc `
  -replace 'android:scheme="bloodtour"', 'android:scheme="plasmaagrios"' `
  -replace 'android:label="Blood Tour"', 'android:label="AgriOS Blood"' `
  -replace 'android:enableOnBackInvokedCallback="false"', 'android:enableOnBackInvokedCallback="false" android:usesCleartextTraffic="true"' `
  -replace 'android:configChanges="orientation\|screenSize\|keyboardHidden\|fontScale\|uiMode"', 'android:screenOrientation="sensor" android:configChanges="orientation|keyboardHidden|keyboard|screenSize|smallestScreenSize|locale|layoutDirection|fontScale|screenLayout|density|uiMode"'
$manifestPath = Join-Path $buildDir "AndroidManifest.xml"
[IO.File]::WriteAllText($manifestPath, $manifestOut)

Write-Output "==> 7/8 Staging & compiling Java Android host (with AgriLlama + AgriExport)"
Remove-Item -Recurse -Force "$javaStage\*", "$classesDir\*" -ErrorAction SilentlyContinue
Copy-Item "vendor\blood-native\standalone\android\src\dev\bloodnative\tour\*.java" $javaStage -Force
Copy-Item "blood-agri\android-host\*.java" $javaStage -Force

# Wire AgriLlama and AgriExport cleanly into the staged MainActivity.java
$mainJavaPath = Join-Path $javaStage "MainActivity.java"
$mainJava = Get-Content $mainJavaPath -Raw
$mainJava = $mainJava `
  -replace 'private Database database;', "private Database database;`r`n    private AgriLlama agriLlama;`r`n    private AgriExport agriExport;" `
  -replace 'database = new Database\(this,engine\);', "database = new Database(this,engine);`r`n        agriLlama = new AgriLlama(this,engine);`r`n        agriExport = new AgriExport(this,engine);" `
  -replace 'database\.close\(\);', "database.close();`r`n        agriLlama.close();`r`n        agriExport.close();" `
  -replace 'if \(database\.call\(token,name,method,args\)\) return;', "if (database.call(token,name,method,args)) return;`r`n                    if (agriLlama.call(token,name,method,args)) return;`r`n                    if (agriExport.call(token,name,method,args)) return;"
[IO.File]::WriteAllText($mainJavaPath, $mainJava)

$javaFiles = (Get-ChildItem "$javaStage\*.java").FullName
& javac --release 11 -classpath "$platform;$zxingJar" -d $classesDir @javaFiles
if ($LASTEXITCODE -ne 0) { throw "javac failed" }

$classFiles = (Get-ChildItem "$classesDir\dev\bloodnative\tour\*.class").FullName
& "$tools\d8.bat" --min-api 28 --lib $platform --output $apkStage $zxingJar @classFiles
if ($LASTEXITCODE -ne 0) { throw "d8 failed" }

$unsignedApk = Join-Path $buildDir "unsigned.apk"
$alignedApk = Join-Path $buildDir "aligned.apk"
Remove-Item -Force $unsignedApk, $alignedApk -ErrorAction SilentlyContinue

& "$tools\aapt2.exe" link -I $platform --manifest $manifestPath --rename-manifest-package "dev.bloodnative.plasma.agrios" -A $assetsDir --auto-add-overlay -o $unsignedApk
if ($LASTEXITCODE -ne 0) { throw "aapt2 link failed" }

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open($unsignedApk, [System.IO.Compression.ZipArchiveMode]::Update)
try {
  [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$apkStage\classes.dex", "classes.dex", [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
  foreach ($so in (Get-ChildItem "$libDir\*.so")) {
    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $so.FullName, "lib/arm64-v8a/$($so.Name)", [System.IO.Compression.CompressionLevel]::NoCompression) | Out-Null
  }
} finally {
  $zip.Dispose()
}

Write-Output "==> 8/8 Zipaligning, signing, and verifying native Blood + ARM64 llama.cpp APK"
& "$tools\zipalign.exe" -p -f 4 $unsignedApk $alignedApk
if ($LASTEXITCODE -ne 0) { throw "zipalign failed" }

$keystore = Join-Path $buildDir "debug.keystore"
if (-not (Test-Path $keystore)) {
  & keytool -genkeypair -keystore $keystore -alias agrios -storepass android -keypass android -keyalg RSA -validity 3650 -dname "CN=AgriOS Blood Debug"
  if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
}

$finalApk = (Join-Path $repoRoot $OutApk)
& "$tools\apksigner.bat" sign --ks $keystore --ks-pass pass:android --out $finalApk $alignedApk
if ($LASTEXITCODE -ne 0) { throw "apksigner sign failed" }

& "$tools\apksigner.bat" verify --verbose $finalApk
if ($LASTEXITCODE -ne 0) { throw "apksigner verify failed" }

Get-ChildItem "$libDir\*.so" | Select-Object Name, Length
Get-Item $finalApk | Select-Object FullName, Length
Write-Output "SUCCESS: Native Blood + ARM64 llama.cpp Android APK built and verified -> $finalApk"
