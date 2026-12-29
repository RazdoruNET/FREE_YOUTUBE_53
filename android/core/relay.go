package main

import (
	"bufio"
	"bytes"
	"crypto/tls"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"net"
	"net/url"
	"strings"
	"time"
)

type RelayEndpoint struct {
	kind string // https или http
	host string
	port string
	auth string
}

func parseRelay(rawURL, auth string) (*RelayEndpoint, error) {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return nil, err
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "https" && scheme != "http" {
		return nil, fmt.Errorf("релей: поддерживаются https:// и http://, получено %q", scheme)
	}
	host := u.Hostname()
	if host == "" {
		return nil, errors.New("релей: пустой адрес")
	}
	port := u.Port()
	if port == "" {
		if scheme == "https" {
			port = "443"
		} else {
			port = "80"
		}
	}
	return &RelayEndpoint{kind: scheme, host: host, port: port, auth: strings.TrimSpace(auth)}, nil
}

// connectViaRelay открывает туннель CONNECT target через релей. Релей не
// вскрывает TLS: видит только host:port.
func connectViaRelay(relay *RelayEndpoint, target string, timeout time.Duration, resolver *Resolver) (net.Conn, error) {
	if relay == nil {
		return nil, errors.New("релей не настроен")
	}
	raw, err := dialHost(resolver, relay.host, relay.port, timeout)
	if err != nil {
		return nil, err
	}

	var conn net.Conn = raw
	if relay.kind == "https" {
		tlsConn := tls.Client(raw, tlsClientConfig(relay.host, []string{"http/1.1"}))
		if err := tlsConn.Handshake(); err != nil {
			raw.Close()
			return nil, err
		}
		conn = tlsConn
	}

	_ = conn.SetDeadline(time.Now().Add(timeout))
	var req strings.Builder
	fmt.Fprintf(&req, "CONNECT %s HTTP/1.1\r\nHost: %s\r\n", target, target)
	if relay.auth != "" {
		token := base64.StdEncoding.EncodeToString([]byte(relay.auth))
		fmt.Fprintf(&req, "Proxy-Authorization: Basic %s\r\n", token)
	}
	req.WriteString("\r\n")
	if _, err := io.WriteString(conn, req.String()); err != nil {
		conn.Close()
		return nil, err
	}

	br := bufio.NewReader(conn)
	statusLine, err := br.ReadString('\n')
	if err != nil {
		conn.Close()
		return nil, err
	}
	// дочитываем оставшиеся заголовки ответа
	for {
		line, err := br.ReadString('\n')
		if err != nil {
			conn.Close()
			return nil, err
		}
		if line == "\r\n" || line == "\n" {
			break
		}
	}
	if !strings.Contains(statusLine, " 200") {
		conn.Close()
		return nil, fmt.Errorf("релей отказал: %s", strings.TrimSpace(statusLine))
	}
	_ = conn.SetDeadline(time.Time{})

	if br.Buffered() > 0 {
		buffered := make([]byte, br.Buffered())
		if _, err := io.ReadFull(br, buffered); err == nil {
			return &prefixConn{Conn: conn, prefix: bytes.NewReader(buffered)}, nil
		}
	}
	return conn, nil
}
