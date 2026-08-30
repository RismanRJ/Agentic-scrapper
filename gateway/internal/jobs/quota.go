package jobs

import (
	"context"
	"fmt"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
)

// CheckQuota returns a non-empty reason if the user is over their
// concurrency or hourly-rate limit, checked directly against the jobs
// table rather than a separate Redis counter. jobs is already the source
// of truth for job state (see orchestrator's reconciliation), so a second
// counter would just be a second thing that can drift after a crash for
// no real benefit at this query volume.
func CheckQuota(ctx context.Context, db *pgxpool.Pool, userID uuid.UUID) (reason string, err error) {
	var maxConcurrent, jobsPerHour int
	err = db.QueryRow(ctx, `
		SELECT max_concurrent_jobs, jobs_per_hour FROM quotas WHERE user_id = $1::uuid`,
		userID.String(),
	).Scan(&maxConcurrent, &jobsPerHour)
	if err != nil {
		return "", fmt.Errorf("no quota configured for user: %w", err)
	}

	var running int
	if err := db.QueryRow(ctx, `
		SELECT count(*) FROM jobs WHERE owner_id = $1::uuid AND state IN ('queued', 'running')`,
		userID.String(),
	).Scan(&running); err != nil {
		return "", err
	}
	if running >= maxConcurrent {
		return fmt.Sprintf("concurrent job limit reached (%d/%d)", running, maxConcurrent), nil
	}

	var lastHour int
	if err := db.QueryRow(ctx, `
		SELECT count(*) FROM jobs WHERE owner_id = $1::uuid AND enqueued_at > now() - interval '1 hour'`,
		userID.String(),
	).Scan(&lastHour); err != nil {
		return "", err
	}
	if lastHour >= jobsPerHour {
		return fmt.Sprintf("hourly job limit reached (%d/%d)", lastHour, jobsPerHour), nil
	}

	return "", nil
}
