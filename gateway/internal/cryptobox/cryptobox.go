// Package cryptobox encrypts connector auth credentials at rest (design doc
// §6 bullet 5) with AES-256-GCM, keyed from SECRETS_KEY (32 raw bytes,
// base64-encoded in .env). No connector's stored credentials are ever
// written into connectors.parsed_config or a shared/curated connector copy
// — they live only in connector_credentials, encrypted.
package cryptobox

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/base64"
	"fmt"
)

type Box struct {
	gcm cipher.AEAD
}

// New builds a Box from SECRETS_KEY's base64 value. The key must decode to
// exactly 32 bytes (AES-256).
func New(base64Key string) (*Box, error) {
	key, err := base64.StdEncoding.DecodeString(base64Key)
	if err != nil {
		return nil, fmt.Errorf("SECRETS_KEY is not valid base64: %w", err)
	}
	if len(key) != 32 {
		return nil, fmt.Errorf("SECRETS_KEY must decode to 32 bytes, got %d", len(key))
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	return &Box{gcm: gcm}, nil
}

// Seal encrypts plaintext, returning (ciphertext, nonce) for separate
// storage in connector_credentials' two bytea columns.
func (b *Box) Seal(plaintext []byte) (ciphertext, nonce []byte, err error) {
	nonce = make([]byte, b.gcm.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		return nil, nil, err
	}
	ciphertext = b.gcm.Seal(nil, nonce, plaintext, nil)
	return ciphertext, nonce, nil
}

// Open decrypts ciphertext using the given nonce.
func (b *Box) Open(ciphertext, nonce []byte) ([]byte, error) {
	return b.gcm.Open(nil, nonce, ciphertext, nil)
}
