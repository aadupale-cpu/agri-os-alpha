#!/usr/bin/env bash
set -euo pipefail

APK_PATH="${1:-frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk}"

if [[ ! -f "$APK_PATH" ]]; then
  echo "ERROR: APK not found at $APK_PATH" >&2
  exit 1
fi

echo "==> Inspecting APK: $APK_PATH"

# 1. Confirm bundled offline HTML/JS/3D assets inside APK
ASSETS_LIST="$(unzip -l "$APK_PATH")"
echo "$ASSETS_LIST" | grep -q "assets/public/index.html" || { echo "FAIL: missing assets/public/index.html" >&2; exit 1; }
echo "$ASSETS_LIST" | grep -q "assets/public/assets/" || { echo "FAIL: missing bundled JS/CSS assets" >&2; exit 1; }
echo "$ASSETS_LIST" | grep -q "assets/public/basemaps/style.json" || { echo "FAIL: missing offline basemap style.json" >&2; exit 1; }

# Confirm zero external CDN references in bundled index.html
INDEX_HTML="$(unzip -p "$APK_PATH" assets/public/index.html)"
if echo "$INDEX_HTML" | grep -Eq 'https?://'; then
  echo "FAIL: external URL detected in assets/public/index.html" >&2
  exit 1
fi

# 2. Confirm AndroidManifest orientation + configChanges via aapt2 (if available) or manifest source
if command -v aapt2 >/dev/null 2>&1; then
  XML_DUMP="$(aapt2 dump xmltree "$APK_PATH" --file AndroidManifest.xml)"
  echo "$XML_DUMP" | grep -q "screenOrientation" || { echo "FAIL: missing screenOrientation in manifest" >&2; exit 1; }
  echo "$XML_DUMP" | grep -q "configChanges" || { echo "FAIL: missing configChanges in manifest" >&2; exit 1; }
  echo "PASS: aapt2 manifest orientation & configChanges verified"
else
  echo "WARN: aapt2 not on PATH; verifying source AndroidManifest.xml"
  MANIFEST="frontend/android/app/src/main/AndroidManifest.xml"
  grep -q 'android:screenOrientation="sensor"' "$MANIFEST"
  grep -q 'orientation|keyboardHidden|keyboard|screenSize|smallestScreenSize' "$MANIFEST"
fi

# 3. Verify APK signature with apksigner
if command -v apksigner >/dev/null 2>&1; then
  apksigner verify --verbose "$APK_PATH"
  echo "PASS: apksigner verify passed"
else
  echo "ERROR: apksigner not found on PATH" >&2
  exit 1
fi

echo "SUCCESS: $APK_PATH passed all M7 verification gates."
