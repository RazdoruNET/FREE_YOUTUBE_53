package main

import (
	"crypto/tls"
	"crypto/x509"
	"os"
	"path/filepath"
	"sync"
)

var (
	rootPoolOnce sync.Once
	rootPoolVal  *x509.CertPool
)

// systemRootPool возвращает пул системных корневых сертификатов.
//
// Go добавляет android-пути к корням только в сборке с GOOS=android
// (goos.IsAndroid). Эмуляторный x86_64-бинарь собирается под GOOS=linux,
// поэтому Android-хранилище читаем сами: /system/etc/security/cacerts.
func systemRootPool() *x509.CertPool {
	rootPoolOnce.Do(func() {
		pool, _ := x509.SystemCertPool()
		if pool == nil {
			pool = x509.NewCertPool()
		}
		dirs := []string{
			"/system/etc/security/cacerts",
			"/apex/com.android.conscrypt/cacerts",
			"/data/misc/keychain/certs-added",
		}
		for _, dir := range dirs {
			entries, err := os.ReadDir(dir)
			if err != nil {
				continue
			}
			for _, entry := range entries {
				if entry.IsDir() {
					continue
				}
				data, err := os.ReadFile(filepath.Join(dir, entry.Name()))
				if err != nil {
					continue
				}
				pool.AppendCertsFromPEM(data)
			}
		}
		rootPoolVal = pool
	})
	return rootPoolVal
}

func tlsClientConfig(serverName string, nextProtos []string) *tls.Config {
	return &tls.Config{
		ServerName: serverName,
		MinVersion: tls.VersionTLS12,
		NextProtos: nextProtos,
		RootCAs:    systemRootPool(),
	}
}
