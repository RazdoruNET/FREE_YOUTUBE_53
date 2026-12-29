package main

import (
	"bytes"
	"encoding/binary"
	"net"
	"strings"
	"time"
)

const (
	sniffTimeout  = 700 * time.Millisecond
	sniffMaxBytes = 16 * 1024
)

// sniffConn читает первые байты клиентского потока, чтобы понять протокол:
// TLS (SNI из ClientHello) или HTTP (заголовок Host). Прочитанные байты не
// теряются: вызывающий оборачивает соединение в prefixConn.
func sniffConn(conn net.Conn) (host string, buf []byte) {
	_ = conn.SetReadDeadline(time.Now().Add(sniffTimeout))
	defer conn.SetReadDeadline(time.Time{})

	tmp := make([]byte, 4096)

	for len(buf) < sniffMaxBytes {
		n, err := conn.Read(tmp)
		if n > 0 {
			buf = append(buf, tmp[:n]...)
		}

		if n > 0 {
			if host, ok := tryParse(buf); ok {
				return host, buf
			}
		}
		if err != nil {
			break
		}
		if !waitMore(buf) {
			break
		}
	}

	if len(buf) > 0 {
		host, _ = tryParse(buf)
	}
	return host, buf
}

func waitMore(buf []byte) bool {
	if len(buf) == 0 {
		return true
	}
	// TLS handshake: ждём, пока придёт вся первая запись.
	if buf[0] == 22 {
		if len(buf) < 5 {
			return true
		}
		if binary.BigEndian.Uint16(buf[3:5]) > 16384 {
			return false
		}
		return true
	}
	// HTTP: ждём конца заголовков.
	for _, method := range []string{"GET ", "POST ", "HEAD ", "PUT ", "OPTIONS ", "PATCH ", "DELETE "} {
		if bytes.HasPrefix(buf, []byte(method)) {
			return bytes.Index(buf, []byte("\r\n\r\n")) < 0
		}
		if len(buf) < len(method) && bytes.HasPrefix([]byte(method), buf) {
			return true
		}
	}
	return false
}

func tryParse(buf []byte) (string, bool) {
	if len(buf) >= 5 && buf[0] == 22 {
		rl := int(binary.BigEndian.Uint16(buf[3:5]))
		if rl <= 0 || rl > 16384 {
			return "", false
		}
		if len(buf) < 5+rl {
			return "", false
		}
		return parseSNI(buf[5 : 5+rl]), true
	}

	for _, method := range []string{"GET ", "POST ", "HEAD ", "PUT ", "OPTIONS ", "PATCH ", "DELETE "} {
		if bytes.HasPrefix(buf, []byte(method)) {
			if i := bytes.Index(buf, []byte("\r\n\r\n")); i >= 0 {
				return parseHTTPHost(buf[:i]), true
			}
			return "", false
		}
	}
	return "", false
}

// parseSNI достаёт server_name из тела handshake-сообщения ClientHello.
func parseSNI(hs []byte) string {
	if len(hs) < 4 || hs[0] != 1 {
		return ""
	}
	msgLen := int(hs[1])<<16 | int(hs[2])<<8 | int(hs[3])
	if msgLen < 38 || len(hs) < 4+msgLen {
		return ""
	}
	body := hs[4 : 4+msgLen]
	// version(2) + random(32)
	p := 34
	if p >= len(body) {
		return ""
	}
	sidLen := int(body[p])
	p += 1 + sidLen
	if p+2 > len(body) {
		return ""
	}
	csLen := int(binary.BigEndian.Uint16(body[p : p+2]))
	p += 2 + csLen
	if p+1 > len(body) {
		return ""
	}
	compLen := int(body[p])
	p += 1 + compLen
	if p+2 > len(body) {
		return ""
	}
	extLen := int(binary.BigEndian.Uint16(body[p : p+2]))
	p += 2
	end := p + extLen
	if end > len(body) {
		end = len(body)
	}
	for p+4 <= end {
		extType := binary.BigEndian.Uint16(body[p : p+2])
		extSize := int(binary.BigEndian.Uint16(body[p+2 : p+4]))
		p += 4
		if p+extSize > end {
			break
		}
		if extType == 0 {
			return parseSNIExtension(body[p : p+extSize])
		}
		p += extSize
	}
	return ""
}

func parseSNIExtension(ext []byte) string {
	if len(ext) < 2 {
		return ""
	}
	listLen := int(binary.BigEndian.Uint16(ext[0:2]))
	end := 2 + listLen
	if end > len(ext) {
		end = len(ext)
	}
	p := 2
	for p+3 <= end {
		nameType := ext[p]
		nameLen := int(binary.BigEndian.Uint16(ext[p+1 : p+3]))
		p += 3
		if p+nameLen > end {
			break
		}
		if nameType == 0 {
			return normalizeHost(string(ext[p : p+nameLen]))
		}
		p += nameLen
	}
	return ""
}

func parseHTTPHost(head []byte) string {
	lines := strings.Split(string(head), "\r\n")
	for _, line := range lines[1:] {
		lower := strings.ToLower(line)
		if strings.HasPrefix(lower, "host:") {
			value := strings.TrimSpace(line[len("host:"):])
			return normalizeHost(stripPort(value))
		}
	}
	return ""
}

func stripPort(host string) string {
	host = strings.TrimSpace(host)
	if strings.HasPrefix(host, "[") {
		if i := strings.LastIndex(host, "]"); i >= 0 {
			return host[1:i]
		}
		return host
	}
	if i := strings.LastIndex(host, ":"); i >= 0 && strings.Count(host, ":") == 1 {
		return host[:i]
	}
	return host
}

// prefixConn сначала отдаёт уже прочитанные при сниффинге байты.
type prefixConn struct {
	net.Conn
	prefix *bytes.Reader
}

func (c *prefixConn) Read(p []byte) (int, error) {
	if c.prefix.Len() > 0 {
		n, err := c.prefix.Read(p)
		if err == nil || n > 0 {
			return n, nil
		}
	}
	return c.Conn.Read(p)
}
