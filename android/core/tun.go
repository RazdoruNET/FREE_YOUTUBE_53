//go:build linux || android

package main

import (
	"fmt"
	"net/netip"
	"time"

	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/adapters/gonet"
	"gvisor.dev/gvisor/pkg/tcpip/header"
	"gvisor.dev/gvisor/pkg/tcpip/link/fdbased"
	"gvisor.dev/gvisor/pkg/tcpip/network/ipv4"
	"gvisor.dev/gvisor/pkg/tcpip/stack"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
	"gvisor.dev/gvisor/pkg/tcpip/transport/udp"
	"gvisor.dev/gvisor/pkg/waiter"
)

const (
	tunNICID       tcpip.NICID = 1
	tunMTU                     = 1500
	tunMaxInFlight             = 512
)

var virtualDNS = netip.MustParseAddr("10.111.222.1")

// startTun поднимает userspace TCP/IP-стек поверх fd VPN-туннеля Android:
// TCP-соединения отдают в Proxy.HandleTCP, UDP нужен только для DNS.
func startTun(fd int, p *Proxy) error {
	linkEP, err := fdbased.New(&fdbased.Options{
		FDs: []int{fd},
		MTU: tunMTU,
	})
	if err != nil {
		return fmt.Errorf("fdbased: %s", err)
	}

	s := stack.New(stack.Options{
		NetworkProtocols:   []stack.NetworkProtocolFactory{ipv4.NewProtocol},
		TransportProtocols: []stack.TransportProtocolFactory{tcp.NewProtocol, udp.NewProtocol},
	})

	if err := s.CreateNIC(tunNICID, linkEP); err != nil {
		return fmt.Errorf("CreateNIC: %s", err)
	}
	if err := s.SetPromiscuousMode(tunNICID, true); err != nil {
		return fmt.Errorf("promiscuous: %s", err)
	}
	if err := s.SetSpoofing(tunNICID, true); err != nil {
		return fmt.Errorf("spoofing: %s", err)
	}

	addr := tcpip.ProtocolAddress{
		Protocol:          ipv4.ProtocolNumber,
		AddressWithPrefix: netip.MustParsePrefix("10.111.222.2/24"),
	}
	if err := s.AddProtocolAddress(tunNICID, addr, stack.AddressProperties{}); err != nil {
		return fmt.Errorf("AddProtocolAddress: %s", err)
	}

	s.SetRouteTable([]tcpip.Route{
		{Destination: header.IPv4EmptySubnet, NIC: tunNICID},
	})

	tcpFwd := tcp.NewForwarder(s, 0, tunMaxInFlight, p.handleTunTCP)
	s.SetTransportProtocolHandler(tcp.ProtocolNumber, tcpFwd.HandlePacket)

	udpFwd := udp.NewForwarder(s, p.handleTunUDP)
	s.SetTransportProtocolHandler(udp.ProtocolNumber, udpFwd.HandlePacket)

	p.logf("VPN-стек запущен: tun fd=%d, адрес %s", fd, addr.AddressWithPrefix)
	select {}
}

func (p *Proxy) handleTunTCP(r *tcp.ForwarderRequest) {
	id := r.ID()
	dst := id.Local

	// Виртуальный DNS-сервер: TCP к нему (DoT-проба Android на :853) сразу
	// сбрасываем, чтобы система быстрее откатилась на обычный UDP DNS.
	if dst.Addr() == virtualDNS {
		r.Complete(true)
		return
	}

	go func() {
		var wq waiter.Queue
		ep, err := r.CreateEndpoint(&wq)
		if err != nil {
			r.Complete(true)
			return
		}
		r.Complete(false)
		conn := gonet.NewTCPConn(&wq, ep)
		p.HandleTCP(conn, dst.Addr(), int(dst.Port()), "")
	}()
}

func (p *Proxy) handleTunUDP(r *udp.ForwarderRequest) bool {
	id := r.ID()
	if id.Local.Port() != 53 {
		// Остальной UDP (QUIC и т.п.) не проксируем: приложения откатятся на TCP.
		return true
	}

	var wq waiter.Queue
	ep, err := r.CreateEndpoint(&wq)
	if err != nil {
		return true
	}
	conn := gonet.NewUDPConn(&wq, ep)

	go func() {
		defer conn.Close()
		buf := make([]byte, 2048)
		for {
			_ = conn.SetReadDeadline(time.Now().Add(60 * time.Second))
			n, err := conn.Read(buf)
			if err != nil {
				return
			}
			if resp := p.handleDNSQuery(buf[:n]); len(resp) > 0 {
				_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
				_, _ = conn.Write(resp)
			}
		}
	}()
	return true
}
