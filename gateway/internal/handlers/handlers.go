package handlers

import (
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"

	"github.com/rismanj/agentic-scrapper/gateway/internal/storage"
)

type Handler struct {
	DB    *pgxpool.Pool
	Redis *redis.Client
	// Optional: without it, boards still load but images have no URL.
	Storage   *storage.Store
	JWTSecret string
}

func New(db *pgxpool.Pool, rdb *redis.Client, store *storage.Store, jwtSecret string) *Handler {
	return &Handler{DB: db, Redis: rdb, Storage: store, JWTSecret: jwtSecret}
}
