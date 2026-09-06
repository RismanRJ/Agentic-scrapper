// Package storage hands the browser short-lived presigned URLs for stored
// assets.
//
// Presigned rather than proxying bytes through the API: the browser fetches
// straight from MinIO, so image loading doesn't occupy an API goroutine per
// tile on a board with a hundred of them. And presigned rather than a public
// bucket, which would make every user's scraped assets world-readable.
//
// The stored copy is used, never the source URL — owning our own copy (§5)
// is what stops a board breaking when a site moves or deletes something.
package storage

import (
	"context"
	"net/url"
	"os"
	"time"

	"github.com/minio/minio-go/v7"
	"github.com/minio/minio-go/v7/pkg/credentials"
)

// Long enough to load and browse a board, short enough that a leaked URL
// stops working quickly.
const presignTTL = 2 * time.Hour

type Store struct {
	client *minio.Client
	bucket string
	// Host the BROWSER should talk to. Inside compose the endpoint is
	// "minio:9000", which resolves for the API but means nothing to a
	// browser — so the signed URL's host is rewritten to a reachable one.
	publicHost string
}

func New() (*Store, error) {
	endpoint := envOr("MINIO_ENDPOINT", "localhost:9000")
	client, err := minio.New(endpoint, &minio.Options{
		Creds: credentials.NewStaticV4(
			os.Getenv("MINIO_ROOT_USER"), os.Getenv("MINIO_ROOT_PASSWORD"), "",
		),
		Secure: false,
	})
	if err != nil {
		return nil, err
	}
	return &Store{
		client:     client,
		bucket:     envOr("MINIO_BUCKET", "scraped-assets"),
		publicHost: envOr("MINIO_PUBLIC_HOST", "localhost:9000"),
	}, nil
}

// PresignedURL returns a temporary read URL for a stored object.
func (s *Store) PresignedURL(ctx context.Context, objectKey string) (string, error) {
	if objectKey == "" {
		return "", nil
	}
	signed, err := s.client.PresignedGetObject(ctx, s.bucket, objectKey, presignTTL, url.Values{})
	if err != nil {
		return "", err
	}
	if s.publicHost != "" {
		signed.Host = s.publicHost
	}
	return signed.String(), nil
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

// Delete removes a stored object.
//
// Used by the retention sweep: the promise is that scraped third-party
// content is gone after its window, and a deleted row with the bytes still
// sitting in the bucket would honour the wording and none of the intent.
func (s *Store) Delete(ctx context.Context, objectKey string) error {
	return s.client.RemoveObject(ctx, s.bucket, objectKey, minio.RemoveObjectOptions{})
}
