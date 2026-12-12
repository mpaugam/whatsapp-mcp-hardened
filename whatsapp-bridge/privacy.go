package main

// Log hygiene.
//
// The bridge's stdout ends up in `docker logs`, which log viewers (Dozzle,
// Portainer, journald forwarders...) often expose far more widely than the
// message store itself. Logs must therefore never carry message content,
// contact or group names, full phone numbers or file paths (media paths embed
// the chat JID). Message IDs, media types, counts and errors are fine.
//
// redactJID keeps just enough of an identifier to correlate log lines while
// debugging ("…34@s.whatsapp.net") without revealing who it is.

import (
	"fmt"
	"os"
	"strings"

	"go.mau.fi/whatsmeow/types"
)

// redactJID masks the user part of a JID (or bare phone number), keeping the
// last two characters and the server. Accepts types.JID, *types.JID, string or
// anything with a String method.
func redactJID(v any) string {
	var s string
	switch t := v.(type) {
	case nil:
		return ""
	case types.JID:
		s = t.String()
	case *types.JID:
		if t == nil {
			return ""
		}
		s = t.String()
	case string:
		s = t
	case fmt.Stringer:
		s = t.String()
	default:
		s = fmt.Sprint(t)
	}
	s = strings.TrimSpace(s)
	if s == "" {
		return ""
	}
	user, server, hasServer := strings.Cut(s, "@")
	// Drop the device suffix ("123:4@s.whatsapp.net") before masking.
	if i := strings.IndexAny(user, ":."); i >= 0 {
		user = user[:i]
	}
	masked := "…"
	if len(user) > 2 {
		masked += user[len(user)-2:]
	}
	if hasServer {
		return masked + "@" + server
	}
	return masked
}

// bridgeLogLevel returns the whatsmeow log level. Upstream logs at DEBUG,
// which dumps protocol nodes (JIDs, push names). Default to INFO.
func bridgeLogLevel() string {
	switch v := strings.ToUpper(strings.TrimSpace(os.Getenv("WHATSAPP_LOG_LEVEL"))); v {
	case "DEBUG", "INFO", "WARN", "ERROR":
		return v
	default:
		return "INFO"
	}
}
