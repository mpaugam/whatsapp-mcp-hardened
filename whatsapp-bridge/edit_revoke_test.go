package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/types"
)

func storeTestMessage(t *testing.T, ms *MessageStore, id, chat string, fromMe bool, ts time.Time, mediaType string) {
	t.Helper()
	if err := ms.StoreChat(chat, "", ts); err != nil {
		t.Fatal(err)
	}
	content := "hello"
	if err := ms.StoreMessage(id, chat, "15145550000", content, ts, fromMe, mediaType, "", "", nil, nil, nil, 0, ""); err != nil {
		t.Fatal(err)
	}
}

func TestLookupAndCheckMessageAction(t *testing.T) {
	ms := newTestMessageStore(t)
	now := time.Now()
	chat := "15145551234@s.whatsapp.net"
	storeTestMessage(t, ms, "OWN", chat, true, now.Add(-5*time.Minute), "")
	storeTestMessage(t, ms, "OLD", chat, true, now.Add(-20*time.Minute), "")
	storeTestMessage(t, ms, "THEIRS", chat, false, now.Add(-1*time.Minute), "")
	storeTestMessage(t, ms, "PHOTO", chat, true, now.Add(-1*time.Minute), "image")

	cases := []struct {
		id       string
		window   time.Duration
		textOnly bool
		wantErr  error // nil = ok; errAny = any error
	}{
		{"OWN", editWindow, true, nil},
		{"OLD", editWindow, true, errAny},
		{"OLD", revokeWindow, false, nil},
		{"THEIRS", revokeWindow, false, errMessageNotOwn},
		{"PHOTO", editWindow, true, errMessageHasMedia},
		{"PHOTO", revokeWindow, false, nil},
	}
	for _, c := range cases {
		msg, err := ms.lookupMessage([]string{chat}, c.id)
		if err != nil {
			t.Fatalf("lookup %s: %v", c.id, err)
		}
		err = checkMessageAction(msg, now, c.window, c.textOnly)
		switch {
		case c.wantErr == nil && err != nil:
			t.Errorf("%s: unexpected error %v", c.id, err)
		case c.wantErr == errAny && err == nil:
			t.Errorf("%s: expected an error", c.id)
		case c.wantErr != nil && c.wantErr != errAny && !errors.Is(err, c.wantErr):
			t.Errorf("%s: error %v, want %v", c.id, err, c.wantErr)
		}
	}

	if _, err := ms.lookupMessage([]string{chat}, "MISSING"); !errors.Is(err, errMessageNotFound) {
		t.Errorf("missing message: %v", err)
	}

	// Deleted messages can be neither edited nor revoked again.
	if err := ms.MarkMessageDeleted("OWN", chat, now); err != nil {
		t.Fatal(err)
	}
	msg, err := ms.lookupMessage([]string{chat}, "OWN")
	if err != nil {
		t.Fatal(err)
	}
	if err := checkMessageAction(msg, now, revokeWindow, false); !errors.Is(err, errMessageDeleted) {
		t.Errorf("deleted message: %v", err)
	}

	// Edits update the stored text.
	if err := ms.UpdateMessageContent("OLD", chat, "fixed"); err != nil {
		t.Fatal(err)
	}
	var content string
	_ = ms.db.QueryRow(`SELECT content FROM messages WHERE id = 'OLD'`).Scan(&content)
	if content != "fixed" {
		t.Errorf("content = %q", content)
	}
}

var errAny = errors.New("any error")

func TestStorageChatCandidatesResolvesLID(t *testing.T) {
	lid := types.NewJID("98765", types.HiddenUserServer)
	pn := types.NewJID("15145551234", types.DefaultUserServer)
	client := newTestClient(&mockLIDStore{pnByLID: map[types.JID]types.JID{lid: pn}})
	got := storageChatCandidates(client, lid.String())
	if len(got) != 2 || got[0] != lid.String() || got[1] != pn.String() {
		t.Fatalf("candidates = %v", got)
	}
	if got := storageChatCandidates(client, pn.String()); len(got) != 1 {
		t.Fatalf("phone JID candidates = %v", got)
	}
}

func TestEditRevokeEndpointsValidate(t *testing.T) {
	ms := newTestMessageStore(t)
	client := newTestClient(&mockLIDStore{})
	const token = "0123456789abcdef0123456789abcdef"
	mux := newRESTMux(client, ms, 8080, token, nil)

	do := func(path, body string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, path, bytes.NewBufferString(body))
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Authorization", "Bearer "+token)
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		return rec
	}

	if rec := do("/api/edit", `{"chat_jid":"1@s.whatsapp.net","message_id":"X"}`); rec.Code != http.StatusBadRequest {
		t.Errorf("edit without text: %d", rec.Code)
	}
	if rec := do("/api/revoke", `{"chat_jid":"","message_id":"X"}`); rec.Code != http.StatusBadRequest {
		t.Errorf("revoke without chat: %d", rec.Code)
	}
	// A disconnected client must refuse before touching WhatsApp.
	rec := do("/api/revoke", `{"chat_jid":"1@s.whatsapp.net","message_id":"X"}`)
	if rec.Code != http.StatusServiceUnavailable {
		t.Errorf("revoke while disconnected: %d", rec.Code)
	}
	var resp SendMessageResponse
	if err := json.NewDecoder(rec.Body).Decode(&resp); err != nil || resp.Success || !strings.Contains(resp.Message, "not connected") {
		t.Errorf("response = %+v, %v", resp, err)
	}

	// Without the token, nothing.
	req := httptest.NewRequest(http.MethodPost, "/api/edit", bytes.NewBufferString(`{}`))
	req.Host = "127.0.0.1:8080"
	unauth := httptest.NewRecorder()
	mux.ServeHTTP(unauth, req)
	if unauth.Code != http.StatusUnauthorized {
		t.Errorf("edit without token: %d", unauth.Code)
	}
}
