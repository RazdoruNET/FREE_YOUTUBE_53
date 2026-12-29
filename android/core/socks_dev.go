package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
)

// startSocksDev поднимает SOCKS5-сервер для локальной отладки ядра на
// компьютере (curl --socks5 127.0.0.1:1080): то же ядро, что и в Android,
// только вместо VPN-туннеля источником соединений выступает SOCKS5.
func startSocksDev(p *Proxy, listen string) error {
	ln, err := net.Listen("tcp", listen)
	if err != nil {
		return err
	}
	p.logf("socks5 dev слушает %s", ln.Addr())
	for {
		conn, err := ln.Accept()
		if err != nil {
			return err
		}
		go handleSocks5(p, conn)
	}
}

func handleSocks5(p *Proxy, conn net.Conn) {
	dstIP, dstPort, hostHint, err := socks5Handshake(conn)
	if err != nil {
		conn.Close()
		return
	}
	p.HandleTCP(conn, dstIP, dstPort, hostHint)
}

func socks5Handshake(conn net.Conn) (netip.Addr, int, string, error) {
	buf := make([]byte, 262)
	if _, err := io.ReadFull(conn, buf[:2]); err != nil {
		return netip.Addr{}, 0, "", err
	}
	if buf[0] != 5 {
		return netip.Addr{}, 0, "", errors.New("не SOCKS5")
	}
	nMethods := int(buf[1])
	if _, err := io.ReadFull(conn, buf[:nMethods]); err != nil {
		return netip.Addr{}, 0, "", err
	}
	if _, err := conn.Write([]byte{5, 0}); err != nil {
		return netip.Addr{}, 0, "", err
	}

	if _, err := io.ReadFull(conn, buf[:4]); err != nil {
		return netip.Addr{}, 0, "", err
	}
	if buf[0] != 5 || buf[1] != 1 {
		return netip.Addr{}, 0, "", fmt.Errorf("SOCKS5: команда %d не поддержана", buf[1])
	}

	var dstIP netip.Addr
	var hostHint string
	switch buf[3] {
	case 1:
		if _, err := io.ReadFull(conn, buf[:4]); err != nil {
			return netip.Addr{}, 0, "", err
		}
		dstIP = netip.AddrFrom4([4]byte{buf[0], buf[1], buf[2], buf[3]})
	case 3:
		if _, err := io.ReadFull(conn, buf[:1]); err != nil {
			return netip.Addr{}, 0, "", err
		}
		nameLen := int(buf[0])
		if _, err := io.ReadFull(conn, buf[:nameLen]); err != nil {
			return netip.Addr{}, 0, "", err
		}
		hostHint = normalizeHost(string(buf[:nameLen]))
	case 4:
		if _, err := io.ReadFull(conn, buf[:16]); err != nil {
			return netip.Addr{}, 0, "", err
		}
		ip, ok := netip.AddrFromSlice(buf[:16])
		if !ok {
			return netip.Addr{}, 0, "", errors.New("SOCKS5: плохой IPv6")
		}
		dstIP = ip
	default:
		return netip.Addr{}, 0, "", errors.New("SOCKS5: неизвестный тип адреса")
	}

	if _, err := io.ReadFull(conn, buf[:2]); err != nil {
		return netip.Addr{}, 0, "", err
	}
	port := int(binary.BigEndian.Uint16(buf[:2]))

	reply := []byte{5, 0, 0, 1, 0, 0, 0, 0, 0, 0}
	if _, err := conn.Write(reply); err != nil {
		return netip.Addr{}, 0, "", err
	}
	return dstIP, port, hostHint, nil
}
