package main

// Editing and revoking ("delete for everyone") messages this account sent.
//
//   POST /api/edit    {"chat_jid", "message_id", "message"}  new text
//   POST /api/revoke  {"chat_jid", "message_id"}
//
// Both only act on messages that are in the local store, were sent by this
// account and are still inside WhatsApp's window. WhatsApp itself accepts an
// out-of-window edit at the protocol level and recipients silently ignore it,
// so checking here is what turns a silent no-op into a clear error.
// whatsmeow builds the protocol messages (Client.BuildEdit, BuildRevoke).

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"google.golang.org/protobuf/proto"
)

const (
	// editWindow is how long after sending WhatsApp lets you edit a message.
	editWindow = 15 * time.Minute
	// revokeWindow is WhatsApp's "delete for everyone" limit (about two and a
	// half days).
	revokeWindow = 60 * time.Hour
)

// MessageActionRequest is the body of /api/edit and /api/revoke.
type MessageActionRequest struct {
	ChatJID   string `json:"chat_jid"`
	MessageID string `json:"message_id"`
	// Message is the replacement text (edit only).
	Message string `json:"message,omitempty"`
}

var (
	errMessageNotFound = errors.New("message not found in the local store")
	errMessageNotOwn   = errors.New("only messages sent from this account can be changed")
	errMessageDeleted  = errors.New("message was already deleted")
	errMessageHasMedia = errors.New("only text messages can be edited")
)

// ownMessage is what the checks need to know about a stored message.
type ownMessage struct {
	ChatJID   string
	IsFromMe  bool
	Timestamp time.Time
	MediaType string
	Deleted   bool
}

// storageChatCandidates returns the chat JID as given plus its phone-number
// form: the store keys direct chats by phone JID, callers may pass a LID.
func storageChatCandidates(client *whatsmeow.Client, chat string) []string {
	chat = strings.TrimSpace(chat)
	out := []string{chat}
	if parsed, err := types.ParseJID(chat); err == nil {
		if pn := resolveUserJID(client, parsed, types.EmptyJID).String(); pn != chat {
			out = append(out, pn)
		}
	}
	return out
}

// lookupMessage finds a stored message by ID in any of the candidate chats.
func (store *MessageStore) lookupMessage(chatJIDs []string, id string) (ownMessage, error) {
	for _, chat := range chatJIDs {
		var (
			isFromMe  bool
			rawTS     any
			mediaType sql.NullString
			deletedAt any
		)
		err := store.db.QueryRow(
			`SELECT is_from_me, timestamp, media_type, deleted_at FROM messages WHERE id = ? AND chat_jid = ?`,
			id, chat,
		).Scan(&isFromMe, &rawTS, &mediaType, &deletedAt)
		if errors.Is(err, sql.ErrNoRows) {
			continue
		}
		if err != nil {
			return ownMessage{}, err
		}
		return ownMessage{
			ChatJID:   chat,
			IsFromMe:  isFromMe,
			Timestamp: anchorTime(rawTS),
			MediaType: mediaType.String,
			Deleted:   deletedAt != nil,
		}, nil
	}
	return ownMessage{}, errMessageNotFound
}

// checkMessageAction validates that msg can still be edited (textOnly) or
// revoked at time now.
func checkMessageAction(msg ownMessage, now time.Time, window time.Duration, textOnly bool) error {
	if !msg.IsFromMe {
		return errMessageNotOwn
	}
	if msg.Deleted {
		return errMessageDeleted
	}
	if textOnly && msg.MediaType != "" {
		return errMessageHasMedia
	}
	if msg.Timestamp.IsZero() {
		return errors.New("message has no usable timestamp")
	}
	if age := now.Sub(msg.Timestamp); age > window {
		return fmt.Errorf("message is %s old; WhatsApp only allows this within %s of sending",
			age.Round(time.Minute), window)
	}
	return nil
}

// UpdateMessageContent stores the new text of an edited message.
func (store *MessageStore) UpdateMessageContent(id, chatJID, content string) error {
	_, err := store.db.Exec(`UPDATE messages SET content = ? WHERE id = ? AND chat_jid = ?`, content, id, chatJID)
	return err
}

func writeActionResponse(w http.ResponseWriter, status int, success bool, message, id string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(SendMessageResponse{Success: success, Message: message, ID: id})
}

// decodeActionRequest parses and validates the common fields.
func decodeActionRequest(w http.ResponseWriter, r *http.Request, needText bool) (MessageActionRequest, bool) {
	var req MessageActionRequest
	if r.Method != http.MethodPost {
		http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
		return req, false
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "Invalid request format", http.StatusBadRequest)
		return req, false
	}
	req.ChatJID = strings.TrimSpace(req.ChatJID)
	req.MessageID = strings.TrimSpace(req.MessageID)
	if req.ChatJID == "" || req.MessageID == "" {
		http.Error(w, "chat_jid and message_id are required", http.StatusBadRequest)
		return req, false
	}
	if needText && strings.TrimSpace(req.Message) == "" {
		http.Error(w, "message (the new text) is required", http.StatusBadRequest)
		return req, false
	}
	return req, true
}

// prepareAction runs the store checks and resolves where to send.
func prepareAction(w http.ResponseWriter, client *whatsmeow.Client, messageStore *MessageStore, req MessageActionRequest, window time.Duration, textOnly bool) (ownMessage, types.JID, bool) {
	if !client.IsConnected() {
		writeActionResponse(w, http.StatusServiceUnavailable, false, "WhatsApp client is not connected. Please wait for reconnection.", "")
		return ownMessage{}, types.JID{}, false
	}
	msg, err := messageStore.lookupMessage(storageChatCandidates(client, req.ChatJID), req.MessageID)
	if errors.Is(err, errMessageNotFound) {
		writeActionResponse(w, http.StatusNotFound, false, err.Error(), "")
		return msg, types.JID{}, false
	}
	if err != nil {
		writeActionResponse(w, http.StatusInternalServerError, false, "store lookup failed: "+err.Error(), "")
		return msg, types.JID{}, false
	}
	if err := checkMessageAction(msg, time.Now(), window, textOnly); err != nil {
		writeActionResponse(w, http.StatusConflict, false, err.Error(), "")
		return msg, types.JID{}, false
	}
	// Address the chat exactly as sendWhatsAppMessage did (PN -> LID).
	target, err := resolveRecipientJID(client, msg.ChatJID)
	if err != nil {
		writeActionResponse(w, http.StatusBadRequest, false, err.Error(), "")
		return msg, types.JID{}, false
	}
	return msg, target, true
}

func registerEditRevokeEndpoints(mux *http.ServeMux, auth func(http.HandlerFunc) http.HandlerFunc, client *whatsmeow.Client, messageStore *MessageStore) {
	mux.HandleFunc("/api/edit", auth(func(w http.ResponseWriter, r *http.Request) {
		req, ok := decodeActionRequest(w, r, true)
		if !ok {
			return
		}
		fmt.Printf("→ /api/edit message_id=%s chat=%s len=%d\n", req.MessageID, redactJID(req.ChatJID), len(req.Message))
		msg, target, ok := prepareAction(w, client, messageStore, req, editWindow, true)
		if !ok {
			return
		}
		edit := client.BuildEdit(target, types.MessageID(req.MessageID), &waE2E.Message{
			Conversation: proto.String(req.Message),
		})
		if _, err := client.SendMessage(context.Background(), target, edit); err != nil {
			writeActionResponse(w, http.StatusInternalServerError, false, "Error sending edit: "+err.Error(), "")
			return
		}
		if err := messageStore.UpdateMessageContent(req.MessageID, msg.ChatJID, req.Message); err != nil {
			fmt.Printf("Warning: edit sent but local copy not updated for message %s: %v\n", req.MessageID, err)
		}
		fmt.Printf("← /api/edit success=true message_id=%s\n", req.MessageID)
		writeActionResponse(w, http.StatusOK, true, "Message edited", req.MessageID)
	}))

	mux.HandleFunc("/api/revoke", auth(func(w http.ResponseWriter, r *http.Request) {
		req, ok := decodeActionRequest(w, r, false)
		if !ok {
			return
		}
		fmt.Printf("→ /api/revoke message_id=%s chat=%s\n", req.MessageID, redactJID(req.ChatJID))
		msg, target, ok := prepareAction(w, client, messageStore, req, revokeWindow, false)
		if !ok {
			return
		}
		// An empty sender means "my own message" for BuildRevoke.
		revoke := client.BuildRevoke(target, types.EmptyJID, types.MessageID(req.MessageID))
		if _, err := client.SendMessage(context.Background(), target, revoke); err != nil {
			writeActionResponse(w, http.StatusInternalServerError, false, "Error sending revoke: "+err.Error(), "")
			return
		}
		if err := messageStore.MarkMessageDeleted(req.MessageID, msg.ChatJID, time.Now()); err != nil {
			fmt.Printf("Warning: revoke sent but local copy not marked deleted for message %s: %v\n", req.MessageID, err)
		}
		fmt.Printf("← /api/revoke success=true message_id=%s\n", req.MessageID)
		writeActionResponse(w, http.StatusOK, true, "Message deleted for everyone", req.MessageID)
	}))
}
