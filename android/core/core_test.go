package main

import (
	"encoding/binary"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"testing"

	"golang.org/x/net/dns/dnsmessage"
)

func TestParseHTTPHost(t *testing.T) {
	head := []byte("GET / HTTP/1.1\r\nHost: WWW.YouTube.com:443\r\nUser-Agent: x\r\n")
	if got := parseHTTPHost(head); got != "www.youtube.com" {
		t.Fatalf("parseHTTPHost = %q", got)
	}
	if got := parseHTTPHost([]byte("GET / HTTP/1.1\r\nUser-Agent: x\r\n")); got != "" {
		t.Fatalf("без Host = %q", got)
	}
}

func TestHostRules(t *testing.T) {
	cases := []struct {
		host  string
		in    bool
		check func(string) bool
	}{
		{"www.youtube.com", true, isYoutubeHost},
		{"rr2---sn.googlevideo.com", true, isYoutubeHost},
		{"notyoutube.com", false, isYoutubeHost},
		{"web.telegram.org", true, isRelayHost},
		{"scontent.cdninstagram.com", true, isRelayHost},
		{"generativelanguage.googleapis.com", true, isRelayHost},
		{"example.com", false, isRelayHost},
	}
	for _, c := range cases {
		if got := c.check(c.host); got != c.in {
			t.Fatalf("%s: got %v, want %v", c.host, got, c.in)
		}
	}
	if !isTelegramIP(netip.MustParseAddr("149.154.167.99")) {
		t.Fatal("149.154.167.99 должен быть DC Telegram")
	}
	if isTelegramIP(netip.MustParseAddr("8.8.8.8")) {
		t.Fatal("8.8.8.8 не DC Telegram")
	}
	if usableAddr(netip.MustParseAddr("127.0.0.1")) || usableAddr(netip.MustParseAddr("10.0.0.1")) {
		t.Fatal("приватные и loopback адреса должны отбрасываться")
	}
	if !usableAddr(netip.MustParseAddr("149.154.167.99")) {
		t.Fatal("публичный адрес должен приниматься")
	}
}

func TestParseSNI(t *testing.T) {
	hello := buildClientHello("www.youtube.com")
	if got := parseSNI(hello[5:]); got != "www.youtube.com" {
		t.Fatalf("parseSNI = %q", got)
	}
	if got := parseSNI([]byte{1, 0, 0, 1, 0}); got != "" {
		t.Fatalf("битый ClientHello дал %q", got)
	}
}

// buildClientHello собирает минимальный ClientHello с нужным SNI.
func buildClientHello(host string) []byte {
	sniName := []byte(host)
	sniEntry := append([]byte{0}, byte(len(sniName)>>8), byte(len(sniName)))
	sniEntry = append(sniEntry, sniName...)
	sniList := append([]byte{byte(len(sniEntry) >> 8), byte(len(sniEntry))}, sniEntry...)
	sniExt := append([]byte{0, 0, byte(len(sniList) >> 8), byte(len(sniList))}, sniList...)
	extensions := append([]byte{byte(len(sniExt) >> 8), byte(len(sniExt))}, sniExt...)

	body := []byte{3, 3}
	body = append(body, make([]byte, 32)...)
	body = append(body, 0)                // session_id
	body = append(body, 0, 2, 0x13, 0x01) // cipher suites
	body = append(body, 1, 0)             // compression
	body = append(body, extensions...)

	hs := []byte{1, byte(len(body) >> 16), byte(len(body) >> 8), byte(len(body))}
	hs = append(hs, body...)

	record := []byte{22, 3, 1, byte(len(hs) >> 8), byte(len(hs))}
	return append(record, hs...)
}

func TestDNSQueryOverDoH(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("name") == "example.com" {
			w.Header().Set("Content-Type", "application/dns-json")
			_, _ = w.Write([]byte(`{"Status":0,"Answer":[{"name":"example.com.","type":1,"TTL":60,"data":"93.184.216.34"}]}`))
			return
		}
		_, _ = w.Write([]byte(`{"Status":0}`))
	}))
	defer srv.Close()

	oldEndpoints := dohEndpoints
	dohEndpoints = []string{srv.URL}
	defer func() { dohEndpoints = oldEndpoints }()

	p := &Proxy{resolver: newResolver(), cfg: &Config{}}

	name, err := dnsmessage.NewName("example.com.")
	if err != nil {
		t.Fatal(err)
	}
	req := dnsmessage.Message{
		Header:    dnsmessage.Header{ID: 0x1234, RecursionDesired: true},
		Questions: []dnsmessage.Question{{Name: name, Type: dnsmessage.TypeA, Class: dnsmessage.ClassINET}},
	}
	raw, err := req.Pack()
	if err != nil {
		t.Fatal(err)
	}

	respRaw := p.handleDNSQuery(raw)
	if respRaw == nil {
		t.Fatal("нет ответа DNS")
	}
	var resp dnsmessage.Message
	if err := resp.Unpack(respRaw); err != nil {
		t.Fatal(err)
	}
	if !resp.Response || resp.ID != 0x1234 || len(resp.Answers) != 1 {
		t.Fatalf("неожиданный ответ: %+v", resp.Header)
	}
	a, ok := resp.Answers[0].Body.(*dnsmessage.AResource)
	if !ok {
		t.Fatalf("тип ответа: %T", resp.Answers[0].Body)
	}
	if netip.AddrFrom4(a.A).String() != "93.184.216.34" {
		t.Fatalf("адрес = %s", netip.AddrFrom4(a.A))
	}
}

func TestBuildClientHelloSanity(t *testing.T) {
	hello := buildClientHello("example.org")
	if len(hello) < 10 || hello[0] != 22 || binary.BigEndian.Uint16(hello[3:5]) != uint16(len(hello)-5) {
		t.Fatalf("битая запись: % x", hello[:5])
	}
}
