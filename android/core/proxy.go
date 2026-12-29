package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"log"
	"net"
	"net/netip"
	"strconv"
	"time"
)

const (
	dialTimeout     = 10 * time.Second
	relayTimeout    = 12 * time.Second
	upstreamTimeout = 8 * time.Second
)

type Proxy struct {
	cfg      *Config
	relay    *RelayEndpoint
	resolver *Resolver
	ca       *CertAuthority
}

func newProxy(cfg *Config) (*Proxy, error) {
	relay := (*RelayEndpoint)(nil)
	if cfg.Relay != "" {
		parsed, err := parseRelay(cfg.Relay, cfg.RelayAuth)
		if err != nil {
			return nil, err
		}
		relay = parsed
	}
	var ca *CertAuthority
	if cfg.DataDir != "" {
		loaded, err := loadOrCreateCA(cfg.DataDir)
		if err != nil {
			return nil, err
		}
		ca = loaded
	}
	return &Proxy{cfg: cfg, relay: relay, resolver: newResolver(), ca: ca}, nil
}

func bytesReader(b []byte) io.Reader { return bytes.NewReader(b) }

func (p *Proxy) logf(format string, args ...any) {
	log.Printf(format, args...)
}

// HandleTCP разбирает одно клиентское TCP-соединение, пришедшее из VPN-туннеля:
// по SNI/Host выбирает релей, локальный MITM для YouTube или прямой проход.
func (p *Proxy) HandleTCP(client net.Conn, dstIP netip.Addr, dstPort int, hostHint string) {
	defer client.Close()

	host := ""
	conn := net.Conn(client)

	if hostHint != "" {
		host = normalizeHost(hostHint)
	} else {
		sniffed, buf := sniffConn(client)
		host = sniffed
		if len(buf) > 0 {
			conn = &prefixConn{Conn: client, prefix: bytes.NewReader(buf)}
		}
	}

	switch {
	case host != "" && isYoutubeHost(host) && p.cfg.YouTubeMode == "local":
		p.handleMITM(conn, host, dstIP, dstPort)
	case host != "" && isYoutubeHost(host):
		p.logf("relay(youtube): %s:%d", host, dstPort)
		p.relayOrDirect(conn, host, dstPort)
	case host != "" && isRelayHost(host):
		p.logf("relay: %s:%d", host, dstPort)
		p.relayOrDirect(conn, host, dstPort)
	case host == "" && dstPort == 443 && isTelegramIP(dstIP):
		p.logf("relay(telegram ip): %s:%d", dstIP, dstPort)
		p.relayOrDirect(conn, dstIP.String(), dstPort)
	default:
		ip := dstIP
		if !ip.IsValid() && host != "" {
			if ips, err := p.resolver.Lookup(context.Background(), host); err == nil && len(ips) > 0 {
				ip = ips[0]
			}
		}
		if !ip.IsValid() {
			p.logf("direct: некуда идти host=%q dst=%s", host, dstIP)
			return
		}
		p.logf("direct: %s:%d host=%q", ip, dstPort, host)
		p.direct(conn, ip, dstPort)
	}
}

func (p *Proxy) relayOrDirect(c net.Conn, target string, port int) {
	targetAddr := net.JoinHostPort(target, strconv.Itoa(port))
	relayConn, err := connectViaRelay(p.relay, targetAddr, relayTimeout, p.resolver)
	if err == nil {
		splice(c, relayConn)
		return
	}
	p.logf("relay недоступен для %s: %v — пробуем напрямую", targetAddr, err)

	if ip, perr := netip.ParseAddr(target); perr == nil {
		p.direct(c, ip, port)
		return
	}
	ips, lerr := p.resolver.Lookup(nil, target)
	if lerr != nil || len(ips) == 0 {
		p.logf("не резолвится %s: %v", target, lerr)
		return
	}
	p.direct(c, ips[0], port)
}

func (p *Proxy) direct(c net.Conn, ip netip.Addr, port int) {
	addr := net.JoinHostPort(ip.String(), strconv.Itoa(port))
	up, err := net.DialTimeout("tcp", addr, dialTimeout)
	if err != nil {
		p.logf("direct dial %s: %v", addr, err)
		return
	}
	splice(c, up)
}

// splice гоняет байты в обе стороны, пока одна из сторон не закроется.
func splice(a, b net.Conn) {
	done := make(chan struct{}, 2)
	go func() {
		_, _ = io.Copy(a, b)
		done <- struct{}{}
	}()
	go func() {
		_, _ = io.Copy(b, a)
		done <- struct{}{}
	}()
	<-done
	a.Close()
	b.Close()
	<-done
}

func (p *Proxy) String() string {
	return fmt.Sprintf("proxy relay=%v youtube=%s", p.relay, p.cfg.YouTubeMode)
}
