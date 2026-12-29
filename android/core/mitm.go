package main

import (
	"bufio"
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"strconv"
	"strings"
	"time"
)

// handleMITM вскрывает TLS для доменов YouTube (как десктопный прокси):
// клиенту отдаётся сертификат нашего CA, наверх уходим с SNI=google.com и
// подменённой версией первой TLS-записи (0x0305) — ТСПУ пропускает такой
// ClientHello, а Google роутит запрос по заголовку Host.
func (p *Proxy) handleMITM(clientConn net.Conn, host string, dstIP netip.Addr, dstPort int) {
	if p.ca == nil {
		p.logf("mitm: нет CA (data-dir не задан) — %s", host)
		return
	}

	tlsCfg := &tls.Config{
		GetCertificate: func(chi *tls.ClientHelloInfo) (*tls.Certificate, error) {
			name := normalizeHost(chi.ServerName)
			if name == "" {
				name = host
			}
			return p.ca.leafFor(name)
		},
		NextProtos: []string{"http/1.1"},
		MinVersion: tls.VersionTLS12,
	}

	clientTLS := tls.Server(clientConn, tlsCfg)
	_ = clientTLS.SetDeadline(time.Now().Add(15 * time.Second))
	if err := clientTLS.Handshake(); err != nil {
		p.logf("mitm: рукопожатие с клиентом (%s) не удалось: %v", host, err)
		return
	}
	_ = clientTLS.SetDeadline(time.Time{})
	defer clientTLS.Close()

	req, err := http.ReadRequest(bufio.NewReader(clientTLS))
	if err != nil {
		p.logf("mitm: чтение запроса (%s): %v", host, err)
		return
	}

	reqHost := normalizeHost(stripPort(req.Host))
	if reqHost == "" {
		reqHost = host
	}

	upstream, err := p.dialYouTubeUpstream(reqHost, dstIP)
	if err != nil {
		p.logf("mitm: апстрим %s недоступен: %v", reqHost, err)
		writeSimpleResponse(clientTLS, http.StatusBadGateway, "upstream unavailable")
		return
	}
	defer upstream.Close()

	req.Close = true
	req.Header.Del("Proxy-Connection")
	req.Header.Set("Connection", "close")

	_ = upstream.SetWriteDeadline(time.Now().Add(15 * time.Second))
	if err := req.Write(upstream); err != nil {
		p.logf("mitm: отправка запроса %s: %v", reqHost, err)
		writeSimpleResponse(clientTLS, http.StatusBadGateway, "upstream write failed")
		return
	}
	_ = upstream.SetDeadline(time.Time{})

	resp, err := http.ReadResponse(bufio.NewReader(upstream), req)
	if err != nil {
		p.logf("mitm: чтение ответа %s: %v", reqHost, err)
		writeSimpleResponse(clientTLS, http.StatusBadGateway, "upstream read failed")
		return
	}
	defer resp.Body.Close()

	resp.Close = true
	resp.Header.Set("Connection", "close")
	_ = clientTLS.SetWriteDeadline(time.Time{})
	if err := resp.Write(clientTLS); err != nil {
		p.logf("mitm: запись ответа %s: %v", reqHost, err)
	}
	p.logf("mitm: %s %s -> %d", req.Method, reqHost, resp.StatusCode)
}

func (p *Proxy) dialYouTubeUpstream(host string, fallbackIP netip.Addr) (net.Conn, error) {
	ctx, cancel := context.WithTimeout(context.Background(), resolveTimeout)
	ips, err := p.resolver.Lookup(ctx, host)
	cancel()
	if err != nil || len(ips) == 0 {
		if fallbackIP.IsValid() {
			ips = []netip.Addr{fallbackIP}
		} else {
			return nil, err
		}
	}

	var lastErr error
	for _, ip := range ips {
		addr := net.JoinHostPort(ip.String(), "443")
		raw, err := net.DialTimeout("tcp", addr, upstreamTimeout)
		if err != nil {
			lastErr = err
			continue
		}
		conn := tls.Client(&patchHelloConn{Conn: raw}, &tls.Config{
			ServerName:         upstreamSNI,
			MinVersion:         tls.VersionTLS12,
			NextProtos:         []string{"http/1.1"},
			InsecureSkipVerify: true, // проверяем вручную ниже: хост ИЛИ SNI
			VerifyConnection: func(cs tls.ConnectionState) error {
				return verifyPeerNames(cs, host, upstreamSNI)
			},
		})
		hsCtx, hsCancel := context.WithTimeout(context.Background(), upstreamTimeout)
		err = conn.HandshakeContext(hsCtx)
		hsCancel()
		if err == nil {
			return conn, nil
		}
		raw.Close()
		lastErr = err
		p.logf("mitm: апстрим %s (%s) не поднялся: %v", host, addr, err)
	}
	if lastErr == nil {
		lastErr = errors.New("нет доступных адресов")
	}
	return nil, lastErr
}

// verifyPeerNames проверяет цепочку до системных корней и имя: при
// подменённом SNI сертификат может быть выписан либо на исходный хост
// (googlevideo), либо на SNI (youtube -> *.google.com).
func verifyPeerNames(cs tls.ConnectionState, names ...string) error {
	if len(cs.PeerCertificates) == 0 {
		return errors.New("апстрим не предъявил сертификат")
	}
	leaf := cs.PeerCertificates[0]
	intermediates := x509.NewCertPool()
	for _, cert := range cs.PeerCertificates[1:] {
		intermediates.AddCert(cert)
	}
	var lastErr error = errors.New("сертификат не подошёл ни под одно имя")
	for _, name := range names {
		if name == "" {
			continue
		}
		opts := x509.VerifyOptions{DNSName: name, Intermediates: intermediates, Roots: systemRootPool()}
		if _, err := leaf.Verify(opts); err == nil {
			return nil
		} else {
			lastErr = err
		}
	}
	return lastErr
}

// patchHelloConn подменяет версию первой TLS-записи (ClientHello) на 0x0305:
// ТСПУ дропает рукопожатия с привычной 0x0301-0x0304, Google 0x0305 принимает.
type patchHelloConn struct {
	net.Conn
	patched bool
}

// Write подменяет версию первой TLS-записи на 0x0305 и отправляет ClientHello
// двумя TCP-сегментами с паузой: ТСПУ надёжно пропускает такую запись к
// заблокированным по IP edge-адресам googlevideo.
func (c *patchHelloConn) Write(p []byte) (int, error) {
	if !c.patched {
		c.patched = true
		if len(p) >= 5 && p[0] == 22 {
			q := append([]byte(nil), p...)
			q[1], q[2] = 0x03, 0x05
			cut := len(q) / 2
			if n, err := c.Conn.Write(q[:cut]); err != nil {
				return n, err
			}
			time.Sleep(30 * time.Millisecond)
			if _, err := c.Conn.Write(q[cut:]); err != nil {
				return 0, err
			}
			return len(p), nil
		}
	}
	return c.Conn.Write(p)
}

func writeSimpleResponse(w io.Writer, code int, text string) {
	body := []byte(text)
	resp := &http.Response{
		StatusCode:    code,
		Status:        fmt.Sprintf("%d %s", code, http.StatusText(code)),
		ProtoMajor:    1,
		ProtoMinor:    1,
		Header:        make(http.Header),
		Body:          io.NopCloser(strings.NewReader(text)),
		ContentLength: int64(len(body)),
	}
	resp.Header.Set("Content-Type", "text/plain; charset=utf-8")
	resp.Header.Set("Connection", "close")
	_ = resp.Write(w)
}

var _ = strconv.Itoa
