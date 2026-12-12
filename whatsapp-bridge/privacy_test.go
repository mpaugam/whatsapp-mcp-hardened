package main

import (
	"os"
	"regexp"
	"strings"
	"testing"

	"go.mau.fi/whatsmeow/types"
)

func TestRedactJID(t *testing.T) {
	cases := []struct {
		in   any
		want string
	}{
		{"15145551234@s.whatsapp.net", "…34@s.whatsapp.net"},
		{"15145551234:12@s.whatsapp.net", "…34@s.whatsapp.net"},
		{"120363012345678901@g.us", "…01@g.us"},
		{"15145551234", "…34"},
		{"7@lid", "…@lid"},
		{"", ""},
		{nil, ""},
		{types.NewJID("33612345678", types.DefaultUserServer), "…78@s.whatsapp.net"},
	}
	for _, c := range cases {
		if got := redactJID(c.in); got != c.want {
			t.Errorf("redactJID(%v) = %q, want %q", c.in, got, c.want)
		}
	}
	var nilJID *types.JID
	if got := redactJID(nilJID); got != "" {
		t.Errorf("redactJID(nil *JID) = %q", got)
	}
}

func TestBridgeLogLevel(t *testing.T) {
	t.Setenv("WHATSAPP_LOG_LEVEL", "")
	if got := bridgeLogLevel(); got != "INFO" {
		t.Fatalf("default level = %q, want INFO", got)
	}
	t.Setenv("WHATSAPP_LOG_LEVEL", "debug")
	if got := bridgeLogLevel(); got != "DEBUG" {
		t.Fatalf("level = %q, want DEBUG", got)
	}
	t.Setenv("WHATSAPP_LOG_LEVEL", "verbose")
	if got := bridgeLogLevel(); got != "INFO" {
		t.Fatalf("unknown level = %q, want INFO", got)
	}
}

// TestNoContentInLogCalls is a cheap static guard: no log or print call in
// the bridge sources may take message content, push names, contact names or
// media paths as an argument. It reads the non-test sources line by line.
func TestNoContentInLogCalls(t *testing.T) {
	logCall := regexp.MustCompile(`(fmt\.Print|logger\.(Infof|Warnf|Errorf|Debugf)|log\.Print)`)
	forbidden := regexp.MustCompile(`[(, ](content|pushName|existingName|localName|dlPath|downloadPath|absPath|req\.Message|payload\.Sender)\b`)
	lenCall := regexp.MustCompile(`len\([^()]*\)`)
	entries, err := os.ReadDir(".")
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range entries {
		name := e.Name()
		if !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		data, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		lines := strings.Split(string(data), "\n")
		for i, line := range lines {
			if !logCall.MatchString(line) {
				continue
			}
			// Include a continuation line for calls split over two lines.
			stmt := line
			if i+1 < len(lines) && !strings.HasSuffix(strings.TrimSpace(line), ")") {
				stmt += lines[i+1]
			}
			// A length reveals nothing; drop len(...) before checking.
			stmt = lenCall.ReplaceAllString(stmt, "")
			if forbidden.MatchString(stmt) {
				t.Errorf("%s:%d logs a private value: %s", name, i+1, strings.TrimSpace(stmt))
			}
		}
	}
}
