package cryptobox

import (
	"crypto/rand"
	"encoding/base64"
	"testing"
)

func testKey(t *testing.T) string {
	t.Helper()
	key := make([]byte, 32)
	if _, err := rand.Read(key); err != nil {
		t.Fatal(err)
	}
	return base64.StdEncoding.EncodeToString(key)
}

func TestSealOpenRoundTrip(t *testing.T) {
	box, err := New(testKey(t))
	if err != nil {
		t.Fatal(err)
	}

	plaintext := []byte(`{"cookie":"session=abc123"}`)
	ciphertext, nonce, err := box.Seal(plaintext)
	if err != nil {
		t.Fatal(err)
	}

	got, err := box.Open(ciphertext, nonce)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != string(plaintext) {
		t.Fatalf("round trip mismatch: got %q, want %q", got, plaintext)
	}
}

func TestOpenRejectsTamperedCiphertext(t *testing.T) {
	box, err := New(testKey(t))
	if err != nil {
		t.Fatal(err)
	}
	ciphertext, nonce, err := box.Seal([]byte("secret"))
	if err != nil {
		t.Fatal(err)
	}
	ciphertext[0] ^= 0xFF // flip a bit

	if _, err := box.Open(ciphertext, nonce); err == nil {
		t.Fatal("expected tampered ciphertext to fail authentication, got no error")
	}
}

func TestNewRejectsWrongKeyLength(t *testing.T) {
	shortKey := base64.StdEncoding.EncodeToString([]byte("too short"))
	if _, err := New(shortKey); err == nil {
		t.Fatal("expected error for a key that isn't 32 bytes")
	}
}

func TestNewRejectsInvalidBase64(t *testing.T) {
	if _, err := New("not-valid-base64!!!"); err == nil {
		t.Fatal("expected error for invalid base64")
	}
}
