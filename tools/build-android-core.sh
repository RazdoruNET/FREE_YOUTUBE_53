#!/bin/sh
# Сборка Go-ядра Free YouTube 53 для Android-приложения.
# Бинари кладутся в android/app/src/main/jniLibs/<abi>/libfytcore.so
# и запускаются приложением как отдельный процесс из nativeLibraryDir.
set -eu

cd "$(dirname "$0")/../android/core"
out=../app/src/main/jniLibs
mkdir -p "$out/arm64-v8a" "$out/x86_64" "$out/armeabi-v7a"

# arm64 устройств — обычная android-сборка без cgo.
CGO_ENABLED=0 GOOS=android GOARCH=arm64 \
    go build -trimpath -ldflags="-s -w" -o "$out/arm64-v8a/libfytcore.so" .

# android/amd64 и android/arm требуют cgo/NDK, поэтому для них собираем
# статические linux-бинарники (Go без cgo) — они запускаются на ядре Android.
# x86_64 нужен для эмулятора, armeabi-v7a — для старых 32-битных устройств.
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 \
    go build -trimpath -ldflags="-s -w" -o "$out/x86_64/libfytcore.so" .
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 \
    go build -trimpath -ldflags="-s -w" -o "$out/armeabi-v7a/libfytcore.so" .

ls -l "$out"/*/libfytcore.so
