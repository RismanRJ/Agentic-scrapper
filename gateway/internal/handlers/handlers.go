package handlers

import (
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"
)

type Handler struct {
	DB        *pgxpool.Pool
	Redis     *redis.Client
	JWTSecret string
}

func New(db *pgxpool.Pool, rdb *redis.Client, jwtSecret string) *Handler {
	return &Handler{DB: db, Redis: rdb, JWTSecret: jwtSecret}
}
