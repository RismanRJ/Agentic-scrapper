// Package schedule runs approved connectors on their owner's cadence and
// enforces the retention ceiling on what they produce.
//
// Both halves live in the orchestrator's existing tick rather than in a new
// service: they are periodic database sweeps, and a cron container to run
// two queries would be more moving parts than the work justifies.
package schedule

import (
	"context"
	"log"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"

	"github.com/rismanj/agentic-scrapper/gateway/internal/jobs"
	"github.com/rismanj/agentic-scrapper/gateway/internal/storage"
)

// How many due connectors one tick will start. The tick runs every 30s and
// the tightest plan allows a 15-minute cadence, so this is a burst limit
// rather than a throughput limit: it stops a backlog of never-run
// connectors from filling the queue in one go, and the next tick takes the
// rest. Per-account limits are still enforced separately by quota.
const MaxRunsPerTick = 10

// Due enqueues a run for every approved connector whose cadence has come
// round.
//
// last_run_at is claimed BEFORE enqueueing, in the same statement that
// selects the row. Two orchestrators, or one that restarts mid-tick, would
// otherwise both see the same connector as due and run it twice; the
// UPDATE ... RETURNING makes the claim atomic, so the loser sees nothing to
// do. A run that then fails to enqueue is reverted rather than silently
// waiting a full cycle.
func Due(ctx context.Context, db *pgxpool.Pool, rdb *redis.Client) {
	rows, err := db.Query(ctx, `
		UPDATE connectors SET last_run_at = now()
		WHERE id IN (
		  SELECT id FROM connectors
		  WHERE status = 'approved'
		    AND run_every_minutes > 0
		    AND (last_run_at IS NULL
		         OR last_run_at < now() - (run_every_minutes || ' minutes')::interval)
		  ORDER BY last_run_at NULLS FIRST
		  LIMIT $1
		  FOR UPDATE SKIP LOCKED
		)
		RETURNING id, owner_id, name, COALESCE(last_run_at, now())`,
		MaxRunsPerTick,
	)
	if err != nil {
		log.Printf("schedule: could not find due connectors: %v", err)
		return
	}

	type due struct {
		id, owner uuid.UUID
		name      string
	}
	var claimed []due
	for rows.Next() {
		var d due
		var at time.Time
		if err := rows.Scan(&d.id, &d.owner, &d.name, &at); err != nil {
			log.Printf("schedule: could not read due connector: %v", err)
			continue
		}
		claimed = append(claimed, d)
	}
	rows.Close()

	for _, d := range claimed {
		jobID, err := jobs.Enqueue(ctx, db, rdb, d.owner, d.id)
		if err != nil {
			// Quota is the common case and is not an error: the owner is
			// already running as much as they are allowed. Give the claim
			// back so it retries rather than skipping a whole cycle.
			log.Printf("schedule: %s not run: %v", d.name, err)
			if _, rerr := db.Exec(ctx,
				`UPDATE connectors SET last_run_at = $1 WHERE id = $2::uuid`,
				nil, d.id.String()); rerr != nil {
				log.Printf("schedule: could not release claim on %s: %v", d.name, rerr)
			}
			continue
		}
		log.Printf("schedule: %s -> job %s", d.name, jobID)
	}
}

// Retain deletes scraped content past its connector's retention window.
//
// The window is the promise made about third-party content, so this deletes
// the stored objects too, not just the rows — leaving the images in MinIO
// while the rows disappear would honour the letter of a 7-day maximum and
// none of its point.
//
// Objects are removed first: an orphaned row whose object is already gone
// is recoverable on the next pass, while a row deleted before its object
// leaves nothing that knows the object exists.
func Retain(ctx context.Context, db *pgxpool.Pool, store *storage.Store) {
	rows, err := db.Query(ctx, `
		SELECT i.id, i.storage_path
		FROM items i JOIN connectors c ON c.id = i.connector_id
		WHERE i.scraped_at < now() - (c.retention_days || ' days')::interval
		LIMIT 500`)
	if err != nil {
		log.Printf("retention: could not find expired items: %v", err)
		return
	}

	type expired struct {
		id   uuid.UUID
		path *string
	}
	var items []expired
	for rows.Next() {
		var e expired
		if err := rows.Scan(&e.id, &e.path); err != nil {
			continue
		}
		items = append(items, e)
	}
	rows.Close()
	if len(items) == 0 {
		return
	}

	ids := make([]uuid.UUID, 0, len(items))
	for _, item := range items {
		if item.path != nil && *item.path != "" && store != nil {
			if err := store.Delete(ctx, *item.path); err != nil {
				// Keep the row: it is the only record that this object
				// exists, so dropping it now would strand the object.
				log.Printf("retention: could not delete %s: %v", *item.path, err)
				continue
			}
		}
		ids = append(ids, item.id)
	}
	if len(ids) == 0 {
		return
	}

	tag, err := db.Exec(ctx, `DELETE FROM items WHERE id = ANY($1)`, ids)
	if err != nil {
		log.Printf("retention: could not delete rows: %v", err)
		return
	}
	log.Printf("retention: removed %d expired item(s)", tag.RowsAffected())
}

// RetainBoards deletes moodboards past their owner's retention window.
//
// Keyed off updated_at rather than created_at: a board someone is still
// arranging is in use, and deleting it because it was made a week ago
// would be the wrong reading of retention. Saving a layout touches
// updated_at, so an active board keeps renewing itself and an abandoned
// one ages out.
//
// The window comes from the owner's plan, not from a connector — a board
// mixes items from several connectors, and the account is the thing the
// promise was made to.
func RetainBoards(ctx context.Context, db *pgxpool.Pool) {
	tag, err := db.Exec(ctx, `
		DELETE FROM boards b
		USING users u JOIN plans p ON p.code = u.plan_code
		WHERE u.id = b.owner_id
		  AND b.updated_at < now() - (p.max_retention_days || ' days')::interval`)
	if err != nil {
		log.Printf("retention: could not delete expired boards: %v", err)
		return
	}
	if tag.RowsAffected() > 0 {
		log.Printf("retention: removed %d expired board(s)", tag.RowsAffected())
	}
}
