package main

import (
	"encoding/json"
	"net/netip"
	"os"
	"strings"
	"sync"
)

const (
	upstreamSNI     = "google.com"
	relayDefaultURL = "https://relay.dedbox.pro"
)

var youtubeDomains = []string{
	"youtube.com",
	"googlevideo.com",
	"ytimg.com",
	"ggpht.com",
	"youtu.be",
	"youtube-nocookie.com",
	"youtubeeducation.com",
	"yt.be",
	"youtube.googleapis.com",
	"youtubei.googleapis.com",
}

var telegramDomains = []string{
	"telegram.org",
	"td.ru",
	"t.me",
	"t.gd",
	"tdesktop.com",
	"relay-chat.adw.team",
	"panel.adw.team",
}

var instagramDomains = []string{
	"instagram.com",
	"cdninstagram.com",
	"fbcdn.net",
}

var facebookDomains = []string{
	"facebook.com",
	"fb.com",
	"facebook.net",
	"messenger.com",
	"fbsbx.com",
	"arkoselabs.com",
}

var tiktokDomains = []string{
	"tiktok.com",
	"tiktokv.com",
	"tiktokcdn.com",
	"tiktokcdn-us.com",
	"tiktokv.us",
	"ttwstatic.com",
	"ibytedtos.com",
	"byteoversea.com",
}

var geminiDomains = []string{
	"generativelanguage.googleapis.com",
	"cloudcode-pa.googleapis.com",
	"aiplatform.googleapis.com",
	"oauth2.googleapis.com",
	"accounts.google.com",
	"www.googleapis.com",
	"play.googleapis.com",
	"cloudresourcemanager.googleapis.com",
	"iamcredentials.googleapis.com",
	"monitoring.googleapis.com",
	"gemini.google.com",
	"aistudio.google.com",
	"alkalimakersuite-pa.clients6.google.com",
	"waa-pa.clients6.google.com",
}

var relayHostDomains = concatDomains(telegramDomains, instagramDomains, facebookDomains, tiktokDomains, geminiDomains)

var telegramDCCIDRs = []string{
	"149.154.160.0/20",
	"91.108.56.0/22",
	"194.221.250.0/24",
	"194.221.252.0/24",
	"91.108.4.0/22",
}

var dohEndpoints = []string{
	"https://cloudflare-dns.com/dns-query",
	"https://dns.google/resolve",
}

var (
	telegramDCPrefixesOnce sync.Once
	telegramDCPrefixes     []netip.Prefix
)

func concatDomains(lists ...[]string) []string {
	var out []string
	for _, l := range lists {
		out = append(out, l...)
	}
	return out
}

func normalizeHost(host string) string {
	host = strings.ToLower(strings.TrimSpace(host))
	host = strings.TrimSuffix(host, ".")
	return host
}

func hostIn(host string, domains []string) bool {
	host = normalizeHost(host)
	if host == "" {
		return false
	}
	for _, d := range domains {
		if host == d || strings.HasSuffix(host, "."+d) {
			return true
		}
	}
	return false
}

func isYoutubeHost(host string) bool {
	return hostIn(host, youtubeDomains)
}

func isRelayHost(host string) bool {
	return hostIn(host, relayHostDomains)
}

func isTelegramIP(ip netip.Addr) bool {
	if !ip.IsValid() || !ip.Is4() {
		return false
	}
	telegramDCPrefixesOnce.Do(func() {
		for _, raw := range telegramDCCIDRs {
			if p, err := netip.ParsePrefix(raw); err == nil {
				telegramDCPrefixes = append(telegramDCPrefixes, p)
			}
		}
	})
	for _, p := range telegramDCPrefixes {
		if p.Contains(ip) {
			return true
		}
	}
	return false
}

type Config struct {
	Relay       string `json:"relay"`
	RelayAuth   string `json:"relay_auth"`
	YouTubeMode string `json:"youtube_mode"` // local (MITM) or relay
	DataDir     string `json:"data_dir"`
	Listen      string `json:"listen"` // dev mode SOCKS5 listen address
}

func loadConfig(path string) (*Config, error) {
	cfg := &Config{Relay: relayDefaultURL, YouTubeMode: "local"}
	if path != "" {
		raw, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		if err := json.Unmarshal(raw, cfg); err != nil {
			return nil, err
		}
	}
	if strings.TrimSpace(cfg.Relay) == "" {
		cfg.Relay = relayDefaultURL
	}
	if cfg.YouTubeMode != "relay" {
		cfg.YouTubeMode = "local"
	}
	return cfg, nil
}
