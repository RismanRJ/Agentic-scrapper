package main

import (
	"context"
	"log"

	"github.com/gin-gonic/gin"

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

	h := handlers.New(pool, cfg.JWTSecret)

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
	}

	log.Printf("listening on :%s", cfg.Port)
	if err := r.Run(":" + cfg.Port); err != nil {
		log.Fatalf("server: %v", err)
	}
}
