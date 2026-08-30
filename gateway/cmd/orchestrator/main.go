package main

import (
	"context"
	"fmt"
	"log"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/rismanj/agentic-scrapper/gateway/internal/config"
	"github.com/rismanj/agentic-scrapper/gateway/internal/db"
)

// jobTimeout is how long a job may sit in 'running' before the orchestrator
// assumes its worker died and reconciles it to 'failed'. There's no real
// worker heartbeat yet (that's future work once workers exist beyond tier
// 1) — a fixed timeout is the simplest correct implementation of "no
// worker heartbeat" until one is added.
const jobTimeout = 10 * time.Minute
const reconcileInterval = 30 * time.Second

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

	log.Printf("orchestrator: reconciling stuck jobs every %s (timeout %s)", reconcileInterval, jobTimeout)
	ticker := time.NewTicker(reconcileInterval)
	defer ticker.Stop()
	for {
		reconcile(ctx, pool)
		<-ticker.C
	}
}

func reconcile(ctx context.Context, pool *pgxpool.Pool) {
	// jobTimeout is a compile-time constant, not user input — safe to
	// interpolate into the interval literal.
	query := fmt.Sprintf(`
		UPDATE jobs SET state = 'failed', error = 'timeout: no worker heartbeat', finished_at = now()
		WHERE state = 'running' AND started_at < now() - interval '%d seconds'`,
		int(jobTimeout.Seconds()),
	)
	tag, err := pool.Exec(ctx, query)
	if err != nil {
		log.Printf("reconcile error: %v", err)
		return
	}
	if tag.RowsAffected() > 0 {
		log.Printf("reconciled %d stuck job(s)", tag.RowsAffected())
	}
}
