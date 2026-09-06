// What changed, which is the question the product exists to answer.
//
// Reads from `changes`, which the worker writes once per run, rather than
// deriving anything here. A price drop is a fact about a moment; computing
// it on read from a moving window would let the same event appear and
// disappear depending on when someone looked.
package handlers

import (
	"net/http"
	"strconv"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
)

type changeRow struct {
	ID         string    `json:"id"`
	Connector  string    `json:"connector"`
	Domain     string    `json:"domain"`
	Kind       string    `json:"kind"`
	Title      *string   `json:"title"`
	OldPrice   *float64  `json:"old_price"`
	NewPrice   *float64  `json:"new_price"`
	Currency   *string   `json:"currency"`
	DetectedAt time.Time `json:"detected_at"`
	SourceURL  *string   `json:"source_url"`
}

// ListChanges returns recent changes across everything the caller watches.
func (h *Handler) ListChanges(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	days := clampInt(c.Query("days"), 7, 1, 90)
	limit := clampInt(c.Query("limit"), 200, 1, 500)
	kind := c.Query("kind")

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT ch.id, c.name, c.domain, ch.kind, ch.title, ch.old_price,
		       ch.new_price, ch.currency, ch.detected_at,
		       (SELECT o.source_url FROM observations o
		         WHERE o.connector_id = ch.connector_id
		           AND o.product_key = ch.product_key
		         ORDER BY o.observed_at DESC LIMIT 1)
		FROM changes ch
		JOIN connectors c ON c.id = ch.connector_id
		WHERE ch.owner_id = $1::uuid
		  AND ch.detected_at > now() - ($2 || ' days')::interval
		  AND ($3 = '' OR ch.kind = $3)
		ORDER BY ch.detected_at DESC
		LIMIT $4`,
		ownerID.String(), strconv.Itoa(days), kind, limit,
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list changes"})
		return
	}
	defer rows.Close()

	out := []changeRow{}
	for rows.Next() {
		var r changeRow
		if err := rows.Scan(&r.ID, &r.Connector, &r.Domain, &r.Kind, &r.Title,
			&r.OldPrice, &r.NewPrice, &r.Currency, &r.DetectedAt, &r.SourceURL); err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read changes"})
			return
		}
		out = append(out, r)
	}
	c.JSON(http.StatusOK, out)
}

// PriceHistory returns one product's observed prices over time — the
// evidence behind a change, and the reason observations outlive images.
func (h *Handler) PriceHistory(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	productKey := c.Query("product_key")
	if productKey == "" {
		c.JSON(http.StatusBadRequest, gin.H{"error": "product_key is required"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT observed_at, price, currency, in_stock, title
		FROM observations
		WHERE owner_id = $1::uuid AND product_key = $2
		ORDER BY observed_at`,
		ownerID.String(), productKey,
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read history"})
		return
	}
	defer rows.Close()

	type point struct {
		At       time.Time `json:"at"`
		Price    *float64  `json:"price"`
		Currency *string   `json:"currency"`
		InStock  *bool     `json:"in_stock"`
		Title    *string   `json:"title"`
	}
	out := []point{}
	for rows.Next() {
		var p point
		if err := rows.Scan(&p.At, &p.Price, &p.Currency, &p.InStock, &p.Title); err != nil {
			continue
		}
		out = append(out, p)
	}
	c.JSON(http.StatusOK, out)
}

// Summary is the dashboard: what moved, and whether anything is broken.
func (h *Handler) Summary(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	days := clampInt(c.Query("days"), 7, 1, 90)

	var drops, rises, added, gone, watched, unhealthy int
	if err := h.DB.QueryRow(c.Request.Context(), `
		SELECT
		  count(*) FILTER (WHERE kind = 'price_drop'),
		  count(*) FILTER (WHERE kind = 'price_rise'),
		  count(*) FILTER (WHERE kind = 'new'),
		  count(*) FILTER (WHERE kind = 'gone')
		FROM changes
		WHERE owner_id = $1::uuid AND detected_at > now() - ($2 || ' days')::interval`,
		ownerID.String(), strconv.Itoa(days),
	).Scan(&drops, &rises, &added, &gone); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not summarise"})
		return
	}

	if err := h.DB.QueryRow(c.Request.Context(), `
		SELECT count(*), count(*) FILTER (WHERE health IN ('degraded', 'broken'))
		FROM connectors WHERE owner_id = $1::uuid AND status = 'approved'`,
		ownerID.String(),
	).Scan(&watched, &unhealthy); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not summarise"})
		return
	}

	c.JSON(http.StatusOK, gin.H{
		"days": days, "price_drops": drops, "price_rises": rises,
		"new_products": added, "gone": gone,
		"watching": watched, "needs_attention": unhealthy,
	})
}

func clampInt(raw string, fallback, min, max int) int {
	n, err := strconv.Atoi(raw)
	if err != nil {
		return fallback
	}
	if n < min {
		return min
	}
	if n > max {
		return max
	}
	return n
}
