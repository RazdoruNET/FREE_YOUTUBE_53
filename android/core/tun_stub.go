//go:build !linux && !android

package main

import "errors"

func recvTunFD(string) (int, error) {
	return -1, errors.New("приём tun fd поддержан только на Android/Linux")
}

func startTun(int, *Proxy) error {
	return errors.New("VPN-стек поддержан только на Android/Linux")
}
