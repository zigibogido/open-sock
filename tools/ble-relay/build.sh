#!/bin/sh
# Rebuild + sign the BLE relay app. Needs work/ble-relay/sdk (build-tools 33.0.2 + android-33 android.jar), javac, keytool.
set -e
cd "$(dirname "$0")"; ROOT=$(cd ../..; pwd); SDK=$ROOT/work/ble-relay/sdk; BT=$SDK/build-tools/33.0.2; OUT=$ROOT/work/ble-relay/build
rm -rf "$OUT"; mkdir -p "$OUT/classes"
javac -source 8 -target 8 -cp "$SDK/platforms/android-33/android.jar" -d "$OUT/classes" MainActivity.java
"$BT/d8" --lib "$SDK/platforms/android-33/android.jar" --output "$OUT" "$OUT"/classes/com/blerelay/app/*.class
"$BT/aapt" package -f -M AndroidManifest.xml -I "$SDK/platforms/android-33/android.jar" -F "$OUT/unsigned.apk"
(cd "$OUT" && "$BT/aapt" add unsigned.apk classes.dex)
KS=$ROOT/work/ble-relay/debug.keystore
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -storepass android -keypass android -alias k -dname CN=x -keyalg RSA -validity 10000
"$BT/zipalign" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --out "$ROOT/work/ble-relay/signed.apk" "$OUT/aligned.apk"
echo built work/ble-relay/signed.apk
