//go:build linux || android

package main

import (
	"fmt"
	"time"

	"golang.org/x/sys/unix"
)

// recvTunFD подключается к unix-сокету Android-приложения и принимает
// file descriptor VPN-туннеля через SCM_RIGHTS.
func recvTunFD(socketName string) (int, error) {
	fd, err := unix.Socket(unix.AF_UNIX, unix.SOCK_STREAM, 0)
	if err != nil {
		return -1, err
	}

	var lastErr error
	deadline := time.Now().Add(10 * time.Second)
	for {
		lastErr = unix.Connect(fd, &unix.SockaddrUnix{Name: socketName})
		if lastErr == nil {
			break
		}
		if time.Now().After(deadline) {
			unix.Close(fd)
			return -1, lastErr
		}
		time.Sleep(100 * time.Millisecond)
	}

	buf := make([]byte, 16)
	oob := make([]byte, unix.CmsgSpace(4))
	n, oobn, _, _, err := unix.Recvmsg(fd, buf, oob, 0)
	if err != nil {
		unix.Close(fd)
		return -1, err
	}
	if n == 0 || oobn == 0 {
		unix.Close(fd)
		return -1, fmt.Errorf("сокет закрыт без fd (%d байт, %d oob)", n, oobn)
	}
	cmsgs, err := unix.ParseSocketControlMessage(oob[:oobn])
	if err != nil || len(cmsgs) == 0 {
		unix.Close(fd)
		return -1, fmt.Errorf("не разобраны контрольные сообщения: %v", err)
	}
	fds, err := unix.ParseUnixRights(&cmsgs[0])
	if err != nil || len(fds) == 0 {
		unix.Close(fd)
		return -1, fmt.Errorf("нет fd в SCM_RIGHTS: %v", err)
	}
	unix.Close(fd)
	return fds[0], nil
}
