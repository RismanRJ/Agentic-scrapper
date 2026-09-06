// Package plans is the single answer to "what is this account allowed to
// do", and the single place that writes those limits into the row the job
// path reads.
//
// The limits live in the plans table rather than in Go so pricing can be
// changed without a deploy, and they are copied into `quotas` on
// assignment rather than joined at read time — the job path already reads
// quotas, an admin can still override one account without inventing a plan
// for it, and a plan change is an explicit event rather than something
// that silently rewrites history for every past job.
package plans

import (
	"context"
	"fmt"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Plan struct {
	Code               string `json:"code"`
	Name               string `json:"name"`
	PriceCents         int    `json:"price_cents"`
	Currency           string `json:"currency"`
	MinIntervalMinutes int    `json:"min_interval_minutes"`
	MaxConcurrentJobs  int    `json:"max_concurrent_jobs"`
	JobsPerHour        int    `json:"jobs_per_hour"`
	StorageBytesCap    int64  `json:"storage_bytes_cap"`
	MaxRetentionDays   int    `json:"max_retention_days"`
	SortOrder          int    `json:"sort_order"`
}

const selectPlan = `SELECT code, name, price_cents, currency, min_interval_minutes,
	max_concurrent_jobs, jobs_per_hour, storage_bytes_cap, max_retention_days,
	sort_order FROM plans`

// All returns the catalogue, cheapest first — the pricing page.
func All(ctx context.Context, db *pgxpool.Pool) ([]Plan, error) {
	rows, err := db.Query(ctx, selectPlan+` ORDER BY sort_order`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := []Plan{}
	for rows.Next() {
		var p Plan
		if err := rows.Scan(&p.Code, &p.Name, &p.PriceCents, &p.Currency,
			&p.MinIntervalMinutes, &p.MaxConcurrentJobs, &p.JobsPerHour,
			&p.StorageBytesCap, &p.MaxRetentionDays, &p.SortOrder); err != nil {
			return nil, err
		}
		out = append(out, p)
	}
	return out, rows.Err()
}

// ForUser returns the plan an account is on.
func ForUser(ctx context.Context, db *pgxpool.Pool, userID uuid.UUID) (Plan, error) {
	var p Plan
	err := db.QueryRow(ctx,
		selectPlan+` WHERE code = (SELECT plan_code FROM users WHERE id = $1::uuid)`,
		userID.String(),
	).Scan(&p.Code, &p.Name, &p.PriceCents, &p.Currency, &p.MinIntervalMinutes,
		&p.MaxConcurrentJobs, &p.JobsPerHour, &p.StorageBytesCap,
		&p.MaxRetentionDays, &p.SortOrder)
	return p, err
}

// Assign moves an account onto a plan and copies the plan's limits into
// that account's quota row.
//
// Both in one transaction: a user on the hourly plan whose quota row still
// says one concurrent job has paid for something they cannot use, and the
// failure would show up much later as an unexplained "limit reached".
func Assign(ctx context.Context, db *pgxpool.Pool, userID uuid.UUID, code string) (Plan, error) {
	tx, err := db.Begin(ctx)
	if err != nil {
		return Plan{}, err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var p Plan
	if err := tx.QueryRow(ctx, selectPlan+` WHERE code = $1`, code).Scan(
		&p.Code, &p.Name, &p.PriceCents, &p.Currency, &p.MinIntervalMinutes,
		&p.MaxConcurrentJobs, &p.JobsPerHour, &p.StorageBytesCap,
		&p.MaxRetentionDays, &p.SortOrder,
	); err != nil {
		return Plan{}, fmt.Errorf("unknown plan %q: %w", code, err)
	}

	if _, err := tx.Exec(ctx,
		`UPDATE users SET plan_code = $1 WHERE id = $2::uuid`, code, userID.String(),
	); err != nil {
		return Plan{}, err
	}
	if _, err := tx.Exec(ctx, `
		INSERT INTO quotas (user_id, max_concurrent_jobs, jobs_per_hour, storage_bytes_cap)
		VALUES ($1::uuid, $2, $3, $4)
		ON CONFLICT (user_id) DO UPDATE SET
			max_concurrent_jobs = EXCLUDED.max_concurrent_jobs,
			jobs_per_hour       = EXCLUDED.jobs_per_hour,
			storage_bytes_cap   = EXCLUDED.storage_bytes_cap`,
		userID.String(), p.MaxConcurrentJobs, p.JobsPerHour, p.StorageBytesCap,
	); err != nil {
		return Plan{}, err
	}

	return p, tx.Commit(ctx)
}

// CheckInterval reports whether a schedule is within a plan's granularity.
//
// Returns the reason it isn't, rather than a bare bool, because "every 30
// minutes needs the Hourly plan" is the whole point of the limit — a
// rejection that doesn't name the plan is just a wall.
func (p Plan) CheckInterval(minutes int) string {
	if minutes == 0 || minutes >= p.MinIntervalMinutes {
		return ""
	}
	return fmt.Sprintf(
		"the %s plan runs a connector at most every %s; %s needs a higher plan",
		p.Name, HumanInterval(p.MinIntervalMinutes), HumanInterval(minutes),
	)
}

// CheckRetention reports whether a retention window fits the plan.
//
// Named the same way CheckInterval is: retention is now something a tier
// sells, so "3 days is your maximum" without saying what buys more is a
// dead end at exactly the moment someone would pay.
func (p Plan) CheckRetention(days int) string {
	if days >= 1 && days <= p.MaxRetentionDays {
		return ""
	}
	if days < 1 {
		return "retention must be at least 1 day"
	}
	return fmt.Sprintf(
		"the %s plan keeps scraped data for up to %d day(s); %d needs a higher plan",
		p.Name, p.MaxRetentionDays, days,
	)
}

// HumanInterval renders minutes the way the limit is sold: hours and days,
// not 1440.
func HumanInterval(minutes int) string {
	switch {
	case minutes <= 0:
		return "manually"
	case minutes%1440 == 0:
		days := minutes / 1440
		if days == 1 {
			return "1 day"
		}
		return fmt.Sprintf("%d days", days)
	case minutes%60 == 0:
		hours := minutes / 60
		if hours == 1 {
			return "1 hour"
		}
		return fmt.Sprintf("%d hours", hours)
	default:
		return fmt.Sprintf("%d minutes", minutes)
	}
}
