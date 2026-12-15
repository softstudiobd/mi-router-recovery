#!/bin/bash
# Build MI Router Universal v19 APK (plain javac + d8 + aapt2, no Gradle).
# Requires: JDK 17+ and Android SDK build-tools 34 + platform android-34.
# Env: ANDROID_SDK (default ~/workspace/tools/android-sdk or $HOME/Android/Sdk),
#      JAVA_HOME, KEYSTORE (default ~/.android/debug.keystore, OUTSIDE the repo;
#      generated locally if missing - never commit a keystore).
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_SDK:-${ANDROID_HOME:-$HOME/workspace/tools/android-sdk}}"
[ -d "$SDK" ] || SDK="$HOME/Android/Sdk"
[ -d "$SDK" ] || SDK="/opt/android-sdk"
JDK="${JAVA_HOME:-$HOME/workspace/tools/jdk}"
[ -d "$JDK" ] || JDK="$(dirname "$(dirname "$(readlink -f "$(command -v javac)")")")"
BT="$SDK/build-tools/34.0.0"
[ -d "$BT" ] || BT="$(ls -d "$SDK"/build-tools/*/ 2>/dev/null | sort -V | tail -1)"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
[ -f "$ANDROID_JAR" ] || ANDROID_JAR="$(ls "$SDK"/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -1)"
KEYSTORE="${KEYSTORE:-$HOME/.android/debug.keystore}"
OUT="${OUT:-../MI_Router_Universal_v19.apk}"
export JAVA_HOME="$JDK"
export PATH="$JDK/bin:$PATH"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/classes" "$WORK/dex" "$WORK/gen"
"$JDK/bin/javac" -source 8 -target 8 -bootclasspath "$ANDROID_JAR" \
  -d "$WORK/classes" src/com/mirouter3/serial17/MainActivity.java
"$BT/d8" --lib "$ANDROID_JAR" --min-api 26 --output "$WORK/dex" \
  $(find "$WORK/classes" -name '*.class')
"$BT/aapt2" compile --dir res -o "$WORK/res.zip"
"$BT/aapt2" link -o "$WORK/unsigned.apk" -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml "$WORK/res.zip"
cd "$WORK/dex" && zip -q "$WORK/unsigned.apk" classes.dex && cd - >/dev/null
"$BT/zipalign" -f 4 "$WORK/unsigned.apk" "$WORK/aligned.apk"
if [ "${UNSIGNED:-0}" = "1" ]; then
  cp "$WORK/aligned.apk" "$OUT"
  ls -lh "$OUT"
  sha256sum "$OUT"
  exit 0
fi
if [ ! -f "$KEYSTORE" ]; then
  mkdir -p "$(dirname "$KEYSTORE")"
  "$JDK/bin/keytool" -genkeypair -keystore "$KEYSTORE" -storepass android \
    -keypass android -alias androiddebugkey -keyalg RSA -keysize 2048 \
    -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
fi
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
  --key-pass pass:android --out "$OUT" "$WORK/aligned.apk"
"$BT/apksigner" verify --verbose "$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
