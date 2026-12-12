package main

// `whatsapp-bridge -healthcheck` for container health probes.
//
// Minimal images have neither curl nor wget, and /api/health requires the
// bearer token, so the binary probes itself. It exits 0 when the REST server
// answers /api/health (200 connected, or 503 while waiting for pairing or
// reconnecting: the process is alive and serving reads either way) and 1
// otherwise. Pass -healthcheck-connected to also require a live WhatsApp
// connection.

import (
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

var (
	healthcheckFlag          = flag.Bool("healthcheck", false, "probe the local REST API and exit (0 = serving)")
	healthcheckConnectedFlag = flag.Bool("healthcheck-connected", false, "like -healthcheck, but also require a WhatsApp connection")
)

// healthcheckRequested reports whether main should run the probe and exit.
func healthcheckRequested() bool {
	return *healthcheckFlag || *healthcheckConnectedFlag
}

// readBridgeTokenNoCreate returns the token from the env or the token file,
// never generating one (a probe must not have side effects).
func readBridgeTokenNoCreate() string {
	if env := strings.TrimSpace(os.Getenv("WHATSAPP_BRIDGE_TOKEN")); env != "" {
		return env
	}
	data, err := os.ReadFile(tokenFilePath)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(data))
}

// probeHost maps a wildcard bind address to loopback.
func probeHost() string {
	h := bridgeBindHost()
	switch h {
	case "", "0.0.0.0":
		return "127.0.0.1"
	case "::", "[::]":
		return "::1"
	}
	return h
}

func runHealthcheck(requireConnected bool) int {
	port := 8080
	if p := os.Getenv("WHATSAPP_BRIDGE_PORT"); p != "" {
		v, err := strconv.Atoi(p)
		if err != nil || v < 1 || v > 65535 {
			fmt.Fprintln(os.Stderr, "healthcheck: invalid WHATSAPP_BRIDGE_PORT")
			return 1
		}
		port = v
	}
	host := probeHost()
	url := "http://" + net.JoinHostPort(host, strconv.Itoa(port)) + "/api/health"
	req, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		fmt.Fprintln(os.Stderr, "healthcheck:", err)
		return 1
	}
	// The Host allow-list accepts loopback spellings; send one it knows even
	// when the probe targets a specific interface address.
	req.Host = "127.0.0.1:" + strconv.Itoa(port)
	if token := readBridgeTokenNoCreate(); token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := (&http.Client{Timeout: 5 * time.Second}).Do(req)
	if err != nil {
		fmt.Fprintln(os.Stderr, "healthcheck:", err)
		return 1
	}
	_ = resp.Body.Close()
	switch {
	case resp.StatusCode == http.StatusOK:
		return 0
	case resp.StatusCode == http.StatusServiceUnavailable && !requireConnected:
		return 0
	default:
		fmt.Fprintln(os.Stderr, "healthcheck: HTTP", resp.StatusCode)
		return 1
	}
}
