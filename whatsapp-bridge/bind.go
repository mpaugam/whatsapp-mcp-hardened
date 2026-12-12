package main

// Network bind configuration for containers.
//
// Upstream binds the REST API to 127.0.0.1, which is right on a workstation
// but unusable when the MCP server runs in a sibling container. Two env vars
// open it up deliberately, without weakening the auth layers in auth.go:
//
//   WHATSAPP_BRIDGE_HOST           bind address (default 127.0.0.1). In Docker,
//                                  0.0.0.0 on an isolated network.
//   WHATSAPP_BRIDGE_ALLOWED_HOSTS  extra Host header values accepted by the
//                                  allow-list, comma-separated, e.g.
//                                  "whatsapp-bridge:8080". Loopback spellings
//                                  are always accepted.
//
// The bearer token stays mandatory on every route.

import (
	"net"
	"os"
	"strconv"
	"strings"
)

const defaultBridgeHost = "127.0.0.1"

// bridgeBindHost returns the address the REST server listens on.
func bridgeBindHost() string {
	if h := strings.TrimSpace(os.Getenv("WHATSAPP_BRIDGE_HOST")); h != "" {
		return h
	}
	return defaultBridgeHost
}

// bridgeListenAddr joins the bind host and port, bracketing IPv6 literals.
func bridgeListenAddr(port int) string {
	return net.JoinHostPort(bridgeBindHost(), strconv.Itoa(port))
}

// extraAllowedHosts parses WHATSAPP_BRIDGE_ALLOWED_HOSTS. Entries are
// lower-cased and must include the port, exactly as the client sends Host.
func extraAllowedHosts() []string {
	var out []string
	for _, h := range strings.Split(os.Getenv("WHATSAPP_BRIDGE_ALLOWED_HOSTS"), ",") {
		h = strings.ToLower(strings.TrimSpace(h))
		if h != "" {
			out = append(out, h)
		}
	}
	return out
}
