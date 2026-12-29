package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/netip"
	"strings"
	"sync"
	"time"
)

const (
	dohTimeout     = 6 * time.Second
	dnsCacheTTL    = 120 * time.Second
	resolveTimeout = 8 * time.Second
)

type dnsCacheEntry struct {
	ips []netip.Addr
	at  time.Time
}

// Resolver: имена резолвим через DNS-over-HTTPS (провайдер подменяет обычные
// A-записи instagram.com на 127.0.0.1), с кешем и откатом на системный DNS.
type Resolver struct {
	mu    sync.Mutex
	cache map[string]dnsCacheEntry
	http  *http.Client
}

// Адреса DoH-серверов: на Android Go без cgo не умеет системный DNS
// (/etc/resolv.conf отсутствует), поэтому DoH-хосты резолвим по известным IP.
var dohBootstrap = map[string][]string{
	"cloudflare-dns.com": {"1.1.1.1:443", "1.0.0.1:443"},
	"dns.google":         {"8.8.8.8:443", "8.8.4.4:443"},
	"dns.google.com":     {"8.8.8.8:443", "8.8.4.4:443"},
}

func newResolver() *Resolver {
	transport := &http.Transport{
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			host, _, err := net.SplitHostPort(addr)
			dialer := &net.Dialer{Timeout: dohTimeout}
			if err != nil {
				return dialer.DialContext(ctx, network, addr)
			}
			if targets, ok := dohBootstrap[host]; ok {
				var lastErr error
				for _, target := range targets {
					conn, derr := dialer.DialContext(ctx, "tcp", target)
					if derr == nil {
						return conn, nil
					}
					lastErr = derr
				}
				return nil, lastErr
			}
			return dialer.DialContext(ctx, network, addr)
		},
		TLSHandshakeTimeout: dohTimeout,
		ForceAttemptHTTP2:   true,
		TLSClientConfig:     &tls.Config{RootCAs: systemRootPool()},
	}
	return &Resolver{
		cache: make(map[string]dnsCacheEntry),
		http:  &http.Client{Timeout: dohTimeout, Transport: transport},
	}
}

func (r *Resolver) Lookup(ctx context.Context, host string) ([]netip.Addr, error) {
	host = normalizeHost(host)
	if host == "" {
		return nil, errors.New("пустой хост")
	}
	if ip, err := netip.ParseAddr(host); err == nil {
		if usableAddr(ip) {
			return []netip.Addr{ip.Unmap()}, nil
		}
		return nil, fmt.Errorf("адрес %s не подходит", host)
	}

	r.mu.Lock()
	if e, ok := r.cache[host]; ok && time.Since(e.at) < dnsCacheTTL {
		r.mu.Unlock()
		return e.ips, nil
	}
	r.mu.Unlock()

	ctx, cancel := context.WithTimeout(ctx, resolveTimeout)
	defer cancel()

	var ips []netip.Addr
	for _, kind := range []string{"A", "AAAA"} {
		got := r.doh(ctx, host, kind)
		for _, ip := range got {
			if usableAddr(ip) && !containsAddr(ips, ip) {
				ips = append(ips, ip)
			}
		}
		if len(ips) > 0 && kind == "A" {
			break
		}
	}

	if len(ips) == 0 {
		addrs, err := net.DefaultResolver.LookupNetIP(ctx, "ip", host)
		for _, ip := range addrs {
			if usableAddr(ip) && !containsAddr(ips, ip) {
				ips = append(ips, ip)
			}
		}
		if len(ips) == 0 && err != nil {
			logf("system dns %s: %v", host, err)
			return nil, err
		}
	}
	if len(ips) == 0 {
		return nil, fmt.Errorf("нет пригодных адресов для %s", host)
	}

	r.mu.Lock()
	r.cache[host] = dnsCacheEntry{ips: ips, at: time.Now()}
	r.mu.Unlock()
	return ips, nil
}

func (r *Resolver) doh(ctx context.Context, host, kind string) []netip.Addr {
	for _, endpoint := range dohEndpoints {
		url := endpoint + "?name=" + host + "&type=" + kind
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
		if err != nil {
			continue
		}
		req.Header.Set("accept", "application/dns-json")
		resp, err := r.http.Do(req)
		if err != nil {
			logf("doh %s (%s): %v", endpoint, host, err)
			continue
		}
		var parsed struct {
			Answer []struct {
				Type int    `json:"type"`
				Data string `json:"data"`
			} `json:"Answer"`
		}
		err = json.NewDecoder(resp.Body).Decode(&parsed)
		resp.Body.Close()
		if err != nil {
			logf("doh %s (%s): разбор ответа: %v", endpoint, host, err)
			continue
		}
		want := 1
		if kind == "AAAA" {
			want = 28
		}
		var out []netip.Addr
		for _, a := range parsed.Answer {
			if a.Type != want {
				continue
			}
			if ip, err := netip.ParseAddr(strings.TrimSpace(a.Data)); err == nil {
				out = append(out, ip)
			}
		}
		if len(out) > 0 {
			return out
		}
	}
	return nil
}

func containsAddr(list []netip.Addr, ip netip.Addr) bool {
	for _, x := range list {
		if x == ip {
			return true
		}
	}
	return false
}

// usableAddr отбрасывает loopback/private/link-local и прочие служебные адреса:
// подменённый DNS иначе увёл бы туннель в локальную сеть устройства.
func usableAddr(ip netip.Addr) bool {
	if !ip.IsValid() {
		return false
	}
	ip = ip.Unmap()
	if ip.IsLoopback() || ip.IsPrivate() || ip.IsUnspecified() ||
		ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() ||
		ip.IsInterfaceLocalMulticast() || ip.IsMulticast() {
		return false
	}
	if ip.Is4() {
		b := ip.As4()
		if b[0] == 0 || (b[0] == 100 && b[1] >= 64 && b[1] <= 127) {
			return false
		}
	}
	return true
}

// dialHost открывает TCP к host:port, резолвя имя через DoH (системный DNS
// на Android недоступен Go-рантайму без cgo). addr — литерал IP:port.
func dialHost(res *Resolver, host, port string, timeout time.Duration) (net.Conn, error) {
	if ip, err := netip.ParseAddr(host); err == nil {
		return net.DialTimeout("tcp", net.JoinHostPort(ip.String(), port), timeout)
	}
	if res != nil {
		ctx, cancel := context.WithTimeout(context.Background(), resolveTimeout)
		ips, err := res.Lookup(ctx, host)
		cancel()
		if err == nil {
			var lastErr error
			for _, ip := range ips {
				conn, derr := net.DialTimeout("tcp", net.JoinHostPort(ip.String(), port), timeout)
				if derr == nil {
					return conn, nil
				}
				lastErr = derr
			}
			if lastErr != nil {
				return nil, lastErr
			}
		}
	}
	return net.DialTimeout("tcp", net.JoinHostPort(host, port), timeout)
}
