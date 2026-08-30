package handlers

import (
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
	State       string     `json:"state"`
	TierReached *int16     `json:"tier_reached"`
	Error       *string    `json:"error"`
	EnqueuedAt  time.Time  `json:"enqueued_at"`
	StartedAt   *time.Time `json:"started_at"`
	FinishedAt  *time.Time `json:"finished_at"`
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
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT id, connector_id, state, tier_reached, error, enqueued_at, started_at, finished_at
		FROM jobs WHERE id = $1::uuid AND owner_id = $2::uuid`,
		jobID.String(), ownerID.String(),
	).Scan(&j.ID, &j.ConnectorID, &j.State, &j.TierReached, &j.Error, &j.EnqueuedAt, &j.StartedAt, &j.FinishedAt)
	if err != nil {
		c.JSON(http.StatusNotFound, gin.H{"error": "job not found"})
		return
	}
	c.JSON(http.StatusOK, j)
}
