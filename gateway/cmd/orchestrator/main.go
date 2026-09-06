package main

import (
	"context"
	"fmt"
	"log"
	"os"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"

	"github.com/rismanj/agentic-scrapper/gateway/internal/allowlist"
	"github.com/rismanj/agentic-scrapper/gateway/internal/config"
	"github.com/rismanj/agentic-scrapper/gateway/internal/db"
	"github.com/rismanj/agentic-scrapper/gateway/internal/schedule"
	"github.com/rismanj/agentic-scrapper/gateway/internal/storage"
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

	// Scheduling enqueues real jobs, so the orchestrator needs the same
	// broker the API pushes to.
	opts, err := redis.ParseURL(os.Getenv("REDIS_URL"))
	if err != nil {
		log.Fatalf("redis url: %v", err)
	}
	rdb := redis.NewClient(opts)
	if err := rdb.Ping(ctx).Err(); err != nil {
		log.Fatalf("redis: %v", err)
	}
	defer rdb.Close()

	// Optional, like the API: without it retention still deletes the rows,
	// it just cannot remove the objects — which it logs rather than hides,
	// because a retention promise half-kept is worth knowing about.
	store, err := storage.New()
	if err != nil {
		log.Printf("object storage unavailable, expired files will not be removed: %v", err)
		store = nil
	}

	// Reuses the reconciliation ticker rather than adding a service or a
	// notification channel: approvals are rare and a sub-minute delay before
	// a newly approved domain becomes reachable is fine. Probes are not —
	// they're synchronous and user-facing, so the probe handler syncs itself
	// rather than waiting on this tick.
	allowlistPath := allowlist.Path()
	proxyContainer := allowlist.Container()

	log.Printf("orchestrator: reconciling stuck jobs every %s (timeout %s)", reconcileInterval, jobTimeout)
	log.Printf("orchestrator: syncing egress allowlist %s -> %s", allowlistPath, proxyContainer)
	ticker := time.NewTicker(reconcileInterval)
	defer ticker.Stop()
	for {
		reconcile(ctx, pool)
		syncAllowlist(ctx, pool, allowlistPath, proxyContainer)
		schedule.Due(ctx, pool, rdb)
		schedule.Retain(ctx, pool, store)
		schedule.RetainBoards(ctx, pool)
		schedule.Digest(ctx, pool)
		<-ticker.C
	}
}

func syncAllowlist(ctx context.Context, pool *pgxpool.Pool, path, container string) {
	changed, err := allowlist.Sync(ctx, pool, path, container)
	if err != nil {
		// Never fatal: a stale allowlist blocks new domains, it doesn't
		// open old ones, so the safe failure mode is to keep serving.
		log.Printf("allowlist sync error: %v", err)
		return
	}
	if changed {
		log.Printf("allowlist updated from approved connectors")
	}
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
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
