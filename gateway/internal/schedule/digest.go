package schedule

import (
	"context"
	"fmt"
	"log"
	"strings"

	"github.com/jackc/pgx/v5/pgxpool"
)

// How often a digest goes out, and the window it covers.
//
// Weekly rather than daily: a digest that arrives every morning saying
// "nothing much" is unsubscribed from, and the thing being watched moves
// on a weekly rhythm anyway — drops, restocks, end-of-season markdowns.
const DigestEveryHours = 168
const DigestWindowDays = 7

// Digest sends each account a summary of what moved.
//
// This is the only thing in the product that brings someone back on its
// own. Everything else notifies about runs they started; nobody logs in
// daily to check whether a competitor changed a price, which is exactly
// why they would pay something to be told.
//
// Sent as an in-app notification, so it is the same object the bell
// already shows and an email sender later has one place to read from.
func Digest(ctx context.Context, db *pgxpool.Pool) {
	rows, err := db.Query(ctx, fmt.Sprintf(`
		SELECT id FROM users
		WHERE digest_enabled
		  AND (digest_last_sent_at IS NULL
		       OR digest_last_sent_at < now() - interval '%d hours')`,
		DigestEveryHours,
	))
	if err != nil {
		log.Printf("digest: could not find due users: %v", err)
		return
	}
	var due []string
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err == nil {
			due = append(due, id)
		}
	}
	rows.Close()

	for _, userID := range due {
		body, worth := summarise(ctx, db, userID)
		// Claim the send either way. A user with nothing to report should
		// not be re-checked every tick for a week, and an empty digest is
		// the fastest way to teach someone to ignore the next one.
		if _, err := db.Exec(ctx,
			`UPDATE users SET digest_last_sent_at = now() WHERE id = $1::uuid`, userID,
		); err != nil {
			log.Printf("digest: could not mark sent for %s: %v", userID, err)
			continue
		}
		if !worth {
			continue
		}
		if _, err := db.Exec(ctx, `
			INSERT INTO notifications (user_id, kind, title, body)
			VALUES ($1::uuid, 'digest', $2, $3)`,
			userID, fmt.Sprintf("Your week: %s", headline(body)), body,
		); err != nil {
			log.Printf("digest: could not write for %s: %v", userID, err)
			continue
		}
		log.Printf("digest: sent to %s", userID)
	}
}

// summarise builds the digest body and says whether it is worth sending.
func summarise(ctx context.Context, db *pgxpool.Pool, userID string) (string, bool) {
	var drops, rises, added, gone int
	if err := db.QueryRow(ctx, fmt.Sprintf(`
		SELECT
		  count(*) FILTER (WHERE kind = 'price_drop'),
		  count(*) FILTER (WHERE kind = 'price_rise'),
		  count(*) FILTER (WHERE kind = 'new'),
		  count(*) FILTER (WHERE kind = 'gone')
		FROM changes
		WHERE owner_id = $1::uuid AND detected_at > now() - interval '%d days'`,
		DigestWindowDays,
	), userID).Scan(&drops, &rises, &added, &gone); err != nil {
		log.Printf("digest: could not count changes for %s: %v", userID, err)
		return "", false
	}

	var broken int
	_ = db.QueryRow(ctx, `
		SELECT count(*) FROM connectors
		WHERE owner_id = $1::uuid AND status = 'approved'
		  AND health IN ('degraded', 'broken')`,
		userID).Scan(&broken)

	if drops+rises+added+gone+broken == 0 {
		return "", false
	}

	var parts []string
	parts = append(parts, plural(drops, "price drop", "price drops"))
	parts = append(parts, plural(rises, "price rise", "price rises"))
	parts = append(parts, plural(added, "new product", "new products"))
	parts = append(parts, plural(gone, "listing gone", "listings gone"))

	kept := parts[:0]
	for _, p := range parts {
		if p != "" {
			kept = append(kept, p)
		}
	}
	body := strings.Join(kept, ", ")

	// The broken-connector line goes last and always shows: it is the one
	// item in a digest that is about the product failing rather than the
	// market moving, and burying it would be self-serving.
	if broken > 0 {
		body += fmt.Sprintf(". %s need attention", plural(broken, "connector", "connectors"))
	}
	return body, true
}

func headline(body string) string {
	if i := strings.Index(body, ","); i > 0 {
		return body[:i]
	}
	return body
}

func plural(n int, one, many string) string {
	switch {
	case n == 0:
		return ""
	case n == 1:
		return fmt.Sprintf("1 %s", one)
	default:
		return fmt.Sprintf("%d %s", n, many)
	}
}
