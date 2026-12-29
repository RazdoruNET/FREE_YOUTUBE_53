package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/netip"
	"strings"
	"time"

	"golang.org/x/net/dns/dnsmessage"
)

// handleDNSQuery отвечает на DNS-запрос из VPN-туннеля (UDP 53):
// A-записи берём через DoH (провайдер подменяет обычные ответы),
// AAAA отдаём пустым (VPN только IPv4 — приложения идут по IPv4).
func (p *Proxy) handleDNSQuery(packet []byte) []byte {
	var parser dnsmessage.Parser
	header, err := parser.Start(packet)
	if err != nil {
		logf("dns: Start: %v", err)
		return nil
	}
	question, err := parser.Question()
	if err != nil {
		logf("dns: Question: %v", err)
		return nil
	}

	resp := dnsmessage.Message{
		Header: dnsmessage.Header{
			ID:                 header.ID,
			Response:           true,
			RecursionDesired:   header.RecursionDesired,
			Authoritative:      true,
			RecursionAvailable: true,
		},
		Questions: []dnsmessage.Question{question},
	}

	host := strings.TrimSuffix(question.Name.String(), ".")

	switch question.Type {
	case dnsmessage.TypeA:
		ctx, cancel := context.WithTimeout(context.Background(), resolveTimeout)
		ips, err := p.resolver.Lookup(ctx, host)
		cancel()
		if err == nil {
			for _, ip := range ips {
				if !ip.Is4() {
					continue
				}
				resp.Answers = append(resp.Answers, dnsmessage.Resource{
					Header: dnsmessage.ResourceHeader{
						Name:  question.Name,
						Type:  dnsmessage.TypeA,
						Class: dnsmessage.ClassINET,
						TTL:   60,
					},
					Body: &dnsmessage.AResource{A: ip.As4()},
				})
			}
		}
		if len(resp.Answers) == 0 {
			resp.RCode = dnsmessage.RCodeServerFailure
			logf("dns: не удалось разрезолвить %s", host)
		} else {
			logf("dns: %s -> %d адрес(ов)", host, len(resp.Answers))
		}
	case dnsmessage.TypeAAAA:
		// Пустой NOERROR: клиенты переключатся на IPv4.
	default:
		resp.RCode = dnsmessage.RCodeSuccess
	}

	out, err := resp.Pack()
	if err != nil {
		return nil
	}
	return out
}

var _ = errors.New
var _ = net.IPv4len
var _ = netip.Addr{}
var _ = time.Second

func logf(format string, args ...any) {
	log.Printf(format, args...)
}
