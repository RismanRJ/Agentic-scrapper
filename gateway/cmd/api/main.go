package main

import (
	"context"
	"log"
	"os"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"

	appauth "github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/config"
	"github.com/rismanj/agentic-scrapper/gateway/internal/db"
	"github.com/rismanj/agentic-scrapper/gateway/internal/handlers"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("config: %v", err)
	}

	ctx := context.Background()
	pool, err := db.Connect(ctx, cfg.DatabaseURL)
	if err != nil {
		log.Fatalf("database: %v", err)
	}
	defer pool.Close()

	redisURL := os.Getenv("REDIS_URL")
	if redisURL == "" {
		log.Fatalf("REDIS_URL is required")
	}
	opts, err := redis.ParseURL(redisURL)
	if err != nil {
		log.Fatalf("redis url: %v", err)
	}
	rdb := redis.NewClient(opts)
	if err := rdb.Ping(ctx).Err(); err != nil {
		log.Fatalf("redis: %v", err)
	}
	defer rdb.Close()

	h := handlers.New(pool, rdb, cfg.JWTSecret)

	r := gin.Default()

	r.GET("/health", func(c *gin.Context) {
		c.JSON(200, gin.H{"status": "ok"})
	})

	r.POST("/auth/register", h.Register)
	r.POST("/auth/login", h.Login)

	authorized := r.Group("/")
	authorized.Use(appauth.RequireJWT(cfg.JWTSecret))
	{
		authorized.GET("/connectors", h.ListConnectors)
		authorized.POST("/connectors", h.CreateConnector)
		authorized.POST("/connectors/:id/submit", h.SubmitConnector)
		// §2a connector builder: URL + description -> proposed skill.md.
		authorized.POST("/probes", h.CreateProbe)
		authorized.GET("/probes/:id", h.GetProbe)
		authorized.POST("/probes/:id/accept", h.AcceptProbe)
		// Curated library: start from vetted work instead of rebuilding it.
		authorized.GET("/library", h.ListLibrary)
		authorized.POST("/library/:id/clone", h.CloneFromLibrary)
		authorized.POST("/jobs", h.CreateJob)
		authorized.GET("/jobs/:id", h.GetJob)
	}

	// §6b review flow. Admin-only: risk tier is what unlocks stealth (§6a),
	// so it must never be self-assignable by a connector's owner.
	admin := r.Group("/admin")
	admin.Use(appauth.RequireJWT(cfg.JWTSecret), appauth.RequireAdmin())
	{
		admin.GET("/connectors", h.ListReviewQueue)
		admin.GET("/connectors/:id", h.ReviewConnector)
		admin.POST("/connectors/:id/approve", h.ApproveConnector)
		admin.POST("/connectors/:id/reject", h.RejectConnector)
	}

	log.Printf("listening on :%s", cfg.Port)
	if err := r.Run(":" + cfg.Port); err != nil {
		log.Fatalf("server: %v", err)
	}
}
