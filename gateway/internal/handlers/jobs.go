package handlers

import (
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"

	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/jobs"
)

type createJobRequest struct {
	ConnectorID string `json:"connector_id" binding:"required"`
}

func (h *Handler) CreateJob(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	var req createJobRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return
	}
	connectorID, err := uuid.Parse(req.ConnectorID)
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector_id"})
		return
	}

	jobID, err := jobs.Enqueue(c.Request.Context(), h.DB, h.Redis, ownerID, connectorID)
	switch {
	case errors.Is(err, jobs.ErrConnectorNotFound):
		c.JSON(http.StatusNotFound, gin.H{"error": err.Error()})
	case errors.Is(err, jobs.ErrConnectorNotApproved):
		c.JSON(http.StatusForbidden, gin.H{"error": err.Error()})
	case errors.Is(err, jobs.ErrQuotaExceeded):
		c.JSON(http.StatusTooManyRequests, gin.H{"error": err.Error()})
	case err != nil:
		c.JSON(http.StatusInternalServerError, gin.H{"error": err.Error()})
	default:
		c.JSON(http.StatusAccepted, gin.H{"id": jobID.String(), "state": "queued"})
	}
}

type jobDetail struct {
	ID          string     `json:"id"`
	ConnectorID string     `json:"connector_id"`
	Connector   string     `json:"connector"`
	State       string     `json:"state"`
	TierReached *int16     `json:"tier_reached"`
	Error       *string    `json:"error"`
	EnqueuedAt  time.Time  `json:"enqueued_at"`
	StartedAt   *time.Time `json:"started_at"`
	FinishedAt  *time.Time `json:"finished_at"`
	// What the run actually did. Was missing from this response entirely,
	// which made a completed run look like it had produced nothing.
	Stats any `json:"stats"`
}

func (h *Handler) GetJob(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	jobID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid job id"})
		return
	}

	var j jobDetail
	var stats []byte
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT j.id, j.connector_id, c.name, j.state, j.tier_reached, j.error,
		       j.enqueued_at, j.started_at, j.finished_at, j.stats
		FROM jobs j JOIN connectors c ON c.id = j.connector_id
		WHERE j.id = $1::uuid AND j.owner_id = $2::uuid`,
		jobID.String(), ownerID.String(),
	).Scan(&j.ID, &j.ConnectorID, &j.Connector, &j.State, &j.TierReached, &j.Error,
		&j.EnqueuedAt, &j.StartedAt, &j.FinishedAt, &stats)
	if err != nil {
		c.JSON(http.StatusNotFound, gin.H{"error": "job not found"})
		return
	}
	if len(stats) > 0 {
		_ = json.Unmarshal(stats, &j.Stats)
	}
	c.JSON(http.StatusOK, j)
}

// ListJobs is the activity feed: what has run, what is running now, and
// what each run actually did.
//
// A scrape takes minutes and happens out of sight, which makes the product
// feel like it is doing nothing. Showing the work is most of the fix.
func (h *Handler) ListJobs(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT j.id, j.connector_id, c.name, j.state, j.tier_reached, j.error,
		       j.enqueued_at, j.started_at, j.finished_at, j.stats
		FROM jobs j JOIN connectors c ON c.id = j.connector_id
		WHERE j.owner_id = $1::uuid
		ORDER BY j.enqueued_at DESC LIMIT 30`,
		ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list runs"})
		return
	}
	defer rows.Close()

	out := []jobDetail{}
	for rows.Next() {
		var j jobDetail
		var stats []byte
		if err := rows.Scan(&j.ID, &j.ConnectorID, &j.Connector, &j.State, &j.TierReached,
			&j.Error, &j.EnqueuedAt, &j.StartedAt, &j.FinishedAt, &stats); err != nil {
			continue
		}
		if len(stats) > 0 {
			_ = json.Unmarshal(stats, &j.Stats)
		}
		out = append(out, j)
	}
	c.JSON(http.StatusOK, out)
}

type jobEvent struct {
	At      time.Time `json:"at"`
	Level   string    `json:"level"`
	Message string    `json:"message"`
}

// JobEvents is a run's own account of itself, in order.
func (h *Handler) JobEvents(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	jobID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid job id"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT at, level, message FROM job_events
		WHERE job_id = $1::uuid AND owner_id = $2::uuid
		ORDER BY id`,
		jobID.String(), ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read run log"})
		return
	}
	defer rows.Close()

	out := []jobEvent{}
	for rows.Next() {
		var e jobEvent
		if err := rows.Scan(&e.At, &e.Level, &e.Message); err != nil {
			continue
		}
		out = append(out, e)
	}
	c.JSON(http.StatusOK, out)
}
