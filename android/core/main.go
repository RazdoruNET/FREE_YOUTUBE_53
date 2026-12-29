package main

import (
	"flag"
	"log"
	"os"
)

func main() {
	log.SetFlags(log.LstdFlags | log.Lmicroseconds)
	log.SetOutput(os.Stdout)

	configPath := flag.String("config", "", "путь к config.json")
	dataDir := flag.String("data-dir", "", "каталог данных (CA, кеш)")
	tunSocket := flag.String("tun-socket", "", "имя unix-сокета, откуда придёт fd VPN-туннеля")
	socksListen := flag.String("socks", "", "адрес SOCKS5-сервера для отладки на компьютере")
	initCA := flag.Bool("init-ca", false, "только создать CA в data-dir и выйти")
	dialTest := flag.String("dial-test", "", "проверка TLS до IP:443 с подменой версии записи (SNI google.com)")
	flag.Parse()

	if *dialTest != "" {
		dialTestTLS(*dialTest)
		return
	}

	if *initCA {
		if *dataDir == "" {
			log.Fatalf("не задан --data-dir")
		}
		if _, err := loadOrCreateCA(*dataDir); err != nil {
			log.Fatalf("CA: %v", err)
		}
		log.Printf("CA готова: %s/%s", *dataDir, caCertFile)
		return
	}

	cfg, err := loadConfig(*configPath)
	if err != nil {
		log.Fatalf("конфиг: %v", err)
	}
	if *dataDir != "" {
		cfg.DataDir = *dataDir
	}
	if *socksListen != "" {
		cfg.Listen = *socksListen
	}

	p, err := newProxy(cfg)
	if err != nil {
		log.Fatalf("инициализация: %v", err)
	}
	log.Printf("Free YouTube 53 core: %s", p)

	if cfg.Listen != "" {
		if err := startSocksDev(p, cfg.Listen); err != nil {
			log.Fatalf("socks dev: %v", err)
		}
		return
	}

	if *tunSocket != "" {
		fd, err := recvTunFD(*tunSocket)
		if err != nil {
			log.Fatalf("приём tun fd: %v", err)
		}
		log.Printf("получен tun fd=%d, запускаем VPN-стек", fd)
		if err := startTun(fd, p); err != nil {
			log.Fatalf("vpn: %v", err)
		}
		return
	}

	flag.Usage()
	os.Exit(2)
}
