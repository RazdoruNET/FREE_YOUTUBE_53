package main

import (
	"crypto/tls"
	"fmt"
	"log"
	"net"
	"time"
)

// dialTestTLS проверяет рукопожатие к IP:443 с SNI google.com и подменённой
// версией первой TLS-записи — диагностика DPI на конкретной сети.
func dialTestTLS(addr string) {
	start := time.Now()
	raw, err := net.DialTimeout("tcp", addr, 8*time.Second)
	if err != nil {
		log.Fatalf("dial %s: %v (%s)", addr, err, time.Since(start))
	}
	log.Printf("TCP %s за %s", addr, time.Since(start))
	patch := &patchHelloConn{Conn: raw}

	cfg := &tls.Config{
		ServerName:         upstreamSNI,
		MinVersion:         tls.VersionTLS12,
		NextProtos:         []string{"http/1.1"},
		InsecureSkipVerify: true,
		CurvePreferences:   []tls.CurveID{tls.X25519, tls.CurveP256},
	}
	conn := tls.Client(patch, cfg)
	hsStart := time.Now()
	if err := conn.Handshake(); err != nil {
		log.Fatalf("handshake: %v (за %s)", err, time.Since(hsStart))
	}
	cs := conn.ConnectionState()
	names := ""
	if len(cs.PeerCertificates) > 0 {
		names = fmt.Sprintf("CN=%s DNS=%v", cs.PeerCertificates[0].Subject.CommonName, cs.PeerCertificates[0].DNSNames)
	}
	log.Printf("handshake OK за %s: %s proto=%x", time.Since(hsStart), names, cs.NegotiatedProtocol)
	conn.Close()
}
