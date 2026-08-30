package jobs

import (
	"context"
	"errors"
	"fmt"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"
)

const ScrapeLightQueue = "scrape.light"
const TaskRunScrapeJob = "tasks.run_scrape_job"

var ErrQuotaExceeded = errors.New("quota exceeded")
var ErrConnectorNotApproved = errors.New("connector is not approved")
var ErrConnectorNotFound = errors.New("connector not found")

// Enqueue validates the connector is approved and owned by the caller,
// checks quota, inserts the jobs row, and pushes the Celery task. If the
// Redis push fails after the row is inserted, the job is marked failed
// immediately rather than left stuck at 'queued' forever.
func Enqueue(ctx context.Context, db *pgxpool.Pool, rdb *redis.Client, ownerID, connectorID uuid.UUID) (uuid.UUID, error) {
	var status string
	err := db.QueryRow(ctx, `
		SELECT status FROM connectors WHERE id = $1::uuid AND owner_id = $2::uuid`,
		connectorID.String(), ownerID.String(),
	).Scan(&status)
	if errors.Is(err, pgx.ErrNoRows) {
		return uuid.UUID{}, ErrConnectorNotFound
	}
	if err != nil {
		return uuid.UUID{}, err
	}
	if status != "approved" {
		return uuid.UUID{}, ErrConnectorNotApproved
	}

	reason, err := CheckQuota(ctx, db, ownerID)
	if err != nil {
		return uuid.UUID{}, err
	}
	if reason != "" {
		return uuid.UUID{}, fmt.Errorf("%w: %s", ErrQuotaExceeded, reason)
	}

	var idStr string
	err = db.QueryRow(ctx, `
		INSERT INTO jobs (connector_id, owner_id, state)
		VALUES ($1::uuid, $2::uuid, 'queued')
		RETURNING id`,
		connectorID.String(), ownerID.String(),
	).Scan(&idStr)
	if err != nil {
		return uuid.UUID{}, err
	}
	jobID, err := uuid.Parse(idStr)
	if err != nil {
		return uuid.UUID{}, err
	}

	if _, err := EnqueueTask(ctx, rdb, ScrapeLightQueue, TaskRunScrapeJob, map[string]any{"job_id": jobID.String()}); err != nil {
		_, _ = db.Exec(ctx, `
			UPDATE jobs SET state = 'failed', error = $1, finished_at = now() WHERE id = $2::uuid`,
			err.Error(), jobID.String(),
		)
		return uuid.UUID{}, fmt.Errorf("could not enqueue task: %w", err)
	}

	return jobID, nil
}
