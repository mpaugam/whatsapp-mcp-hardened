package main

import (
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
)

func startHealthServer(t *testing.T, status int, wantToken string) {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/health" || r.Header.Get("Authorization") != "Bearer "+wantToken {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.WriteHeader(status)
	}))
	t.Cleanup(srv.Close)
	host, port, err := net.SplitHostPort(srv.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("WHATSAPP_BRIDGE_HOST", host)
	t.Setenv("WHATSAPP_BRIDGE_PORT", port)
}

func TestHealthcheck(t *testing.T) {
	const token = "0123456789abcdef0123456789abcdef"
	cases := []struct {
		name             string
		status           int
		token            string
		requireConnected bool
		want             int
	}{
		{"connected", http.StatusOK, token, false, 0},
		{"waiting for pairing", http.StatusServiceUnavailable, token, false, 0},
		{"waiting, connection required", http.StatusServiceUnavailable, token, true, 1},
		{"wrong token", http.StatusOK, "nope-nope-nope-nope", false, 1},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			startHealthServer(t, c.status, token)
			t.Setenv("WHATSAPP_BRIDGE_TOKEN", c.token)
			if got := runHealthcheck(c.requireConnected); got != c.want {
				t.Fatalf("runHealthcheck = %d, want %d", got, c.want)
			}
		})
	}
}

func TestHealthcheckNoServer(t *testing.T) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	_ = l.Close()
	t.Setenv("WHATSAPP_BRIDGE_HOST", "0.0.0.0")
	t.Setenv("WHATSAPP_BRIDGE_PORT", strconv.Itoa(port))
	if got := runHealthcheck(false); got != 1 {
		t.Fatalf("runHealthcheck with nothing listening = %d, want 1", got)
	}
}
