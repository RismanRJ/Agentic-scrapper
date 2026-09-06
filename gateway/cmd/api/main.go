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
	"github.com/rismanj/agentic-scrapper/gateway/internal/storage"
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

	// Optional: the API still serves boards without it, just without image
	// URLs, so a MinIO misconfiguration doesn't take the whole API down.
	store, err := storage.New()
	if err != nil {
		log.Printf("object storage unavailable, images will not load: %v", err)
		store = nil
	}

	h := handlers.New(pool, rdb, store, cfg.JWTSecret)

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
		// Operational settings and lifecycle. An approved connector's config
		// is immutable — fork it to change what it scrapes (operations.go).
		authorized.GET("/connectors/:id", h.GetConnector)
		authorized.PATCH("/connectors/:id", h.UpdateConnector)
		authorized.PUT("/connectors/:id/config", h.SaveConnectorConfig)
		authorized.POST("/connectors/:id/fork", h.ForkConnector)
		authorized.GET("/connectors/:id/impact", h.ConnectorImpact)
		authorized.DELETE("/connectors/:id", h.DeleteConnector)
		authorized.POST("/connectors/:id/scope", h.ScopeConnectorChange)
		// §2a connector builder: URL + description -> proposed skill.md.
		authorized.POST("/probes", h.CreateProbe)
		authorized.GET("/probes/:id", h.GetProbe)
		authorized.POST("/probes/:id/accept", h.AcceptProbe)
		// Curated library: start from vetted work instead of rebuilding it.
		authorized.GET("/library", h.ListLibrary)
		authorized.POST("/library/:id/clone", h.CloneFromLibrary)
		// Moodboard (§8)
		authorized.GET("/items", h.ListItems)
		authorized.GET("/boards", h.ListBoards)
		authorized.POST("/boards", h.CreateBoard)
		authorized.GET("/boards/:id", h.GetBoard)
		authorized.PATCH("/boards/:id", h.RenameBoard)
		authorized.DELETE("/boards/:id", h.DeleteBoard)
		authorized.PUT("/boards/:id/layout", h.SaveLayout)
		authorized.GET("/boards/:id/arrange", h.ArrangeBoard)
		authorized.POST("/jobs", h.CreateJob)
		authorized.GET("/jobs", h.ListJobs)
		authorized.GET("/jobs/:id", h.GetJob)
		authorized.GET("/jobs/:id/events", h.JobEvents)
		authorized.GET("/me", h.Me)
		authorized.GET("/usage", h.Usage)
		// What changed — the question the product exists to answer.
		authorized.GET("/changes", h.ListChanges)
		authorized.GET("/changes/summary", h.Summary)
		authorized.GET("/changes/history", h.PriceHistory)
		authorized.GET("/plans", h.ListPlans)
		// No payment provider is wired: this grants the plan outright, and
		// is the seam a real checkout would call once money has cleared.
		authorized.POST("/plans/change", h.ChangePlan)
		authorized.GET("/notifications", h.ListNotifications)
		authorized.POST("/notifications/read", h.MarkNotificationsRead)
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
