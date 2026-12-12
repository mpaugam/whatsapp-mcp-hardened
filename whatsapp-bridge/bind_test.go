package main

import "testing"

func TestBridgeListenAddr(t *testing.T) {
	t.Setenv("WHATSAPP_BRIDGE_HOST", "")
	if got := bridgeListenAddr(8080); got != "127.0.0.1:8080" {
		t.Fatalf("default addr = %q", got)
	}
	t.Setenv("WHATSAPP_BRIDGE_HOST", "0.0.0.0")
	if got := bridgeListenAddr(8080); got != "0.0.0.0:8080" {
		t.Fatalf("addr = %q", got)
	}
	t.Setenv("WHATSAPP_BRIDGE_HOST", "::")
	if got := bridgeListenAddr(9000); got != "[::]:9000" {
		t.Fatalf("ipv6 addr = %q", got)
	}
}

func TestBuildAllowedHostsExtras(t *testing.T) {
	t.Setenv("WHATSAPP_BRIDGE_ALLOWED_HOSTS", " WhatsApp-Bridge:8080 , ,other:1 ")
	allowed := buildAllowedHosts(8080)
	for _, h := range []string{"127.0.0.1:8080", "localhost:8080", "[::1]:8080", "whatsapp-bridge:8080", "other:1"} {
		if !hostAllowed(h, allowed) {
			t.Errorf("%q should be allowed", h)
		}
	}
	if hostAllowed("whatsapp-bridge:9999", allowed) || hostAllowed("evil.example:8080", allowed) {
		t.Error("unexpected host allowed")
	}
	t.Setenv("WHATSAPP_BRIDGE_ALLOWED_HOSTS", "")
	if len(buildAllowedHosts(8080)) != 3 {
		t.Error("extras should be empty by default")
	}
}
