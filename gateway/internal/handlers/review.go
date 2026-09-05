package handlers

import (
	"errors"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"

	"github.com/rismanj/agentic-scrapper/gateway/internal/allowlist"
	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/skillmd"
)

// The only actions a connector may request without an admin explicitly
// noticing. Anything beyond these is surfaced in the review payload as an
// escalation to be justified (§6b).
var baselineActions = map[string]bool{"read": true, "extract": true}

var validRiskTiers = map[string]bool{"green": true, "yellow": true, "red": true}

// SubmitConnector moves a draft into the review queue. Owner-initiated.
func (h *Handler) SubmitConnector(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	connectorID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector id"})
		return
	}

	var status string
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors SET status = 'pending', submitted_at = now(), updated_at = now()
		WHERE id = $1::uuid AND owner_id = $2::uuid AND status IN ('draft', 'rejected')
		RETURNING status`,
		connectorID.String(), ownerID.String(),
	).Scan(&status)
	if errors.Is(err, pgx.ErrNoRows) {
		// Either not theirs, or already pending/approved — don't leak which.
		c.JSON(http.StatusConflict, gin.H{"error": "connector is not in a submittable state"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not submit connector"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"id": connectorID.String(), "status": status})
}

type reviewRow struct {
	ID          string     `json:"id"`
	Name        string     `json:"name"`
	Domain      string     `json:"domain"`
	Status      string     `json:"status"`
	OwnerEmail  string     `json:"owner_email"`
	SubmittedAt *time.Time `json:"submitted_at"`
}

// ListReviewQueue returns connectors awaiting review, oldest first.
func (h *Handler) ListReviewQueue(c *gin.Context) {
	status := c.DefaultQuery("status", "pending")
	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT c.id, c.name, c.domain, c.status, u.email, c.submitted_at
		FROM connectors c JOIN users u ON u.id = c.owner_id
		WHERE c.status = $1
		ORDER BY c.submitted_at ASC NULLS LAST`,
		status,
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list review queue"})
		return
	}
	defer rows.Close()

	out := []reviewRow{}
	for rows.Next() {
		var r reviewRow
		if err := rows.Scan(&r.ID, &r.Name, &r.Domain, &r.Status, &r.OwnerEmail, &r.SubmittedAt); err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read review queue"})
			return
		}
		out = append(out, r)
	}
	c.JSON(http.StatusOK, out)
}

// ReviewConnector returns everything an admin needs to make the call:
// what the connector will reach, what powers it asks for, and its config.
func (h *Handler) ReviewConnector(c *gin.Context) {
	connectorID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector id"})
		return
	}

	var name, domain, status, rawSkillMD string
	var riskTier *string
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT name, domain, status, raw_skill_md, risk_tier FROM connectors WHERE id = $1::uuid`,
		connectorID.String(),
	).Scan(&name, &domain, &status, &rawSkillMD, &riskTier)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load connector"})
		return
	}

	parsed, parseErr := skillmd.Parse(rawSkillMD)
	review := gin.H{
		"id":        connectorID.String(),
		"name":      name,
		"domain":    domain,
		"status":    status,
		"risk_tier": riskTier,
	}
	if parseErr != nil {
		review["parse_error"] = parseErr.Error()
		c.JSON(http.StatusOK, review)
		return
	}

	// Surface requested powers beyond read/extract rather than making the
	// reviewer diff the YAML by eye.
	requested, escalated := actionsFrom(parsed.Frontmatter)
	review["allowed_actions"] = requested
	review["escalated_actions"] = escalated
	review["requests_escalated_actions"] = len(escalated) > 0
	review["config"] = parsed.Frontmatter
	review["fallback_body"] = parsed.Body

	c.JSON(http.StatusOK, review)
}

func actionsFrom(frontmatter map[string]any) (requested []string, escalated []string) {
	requested = []string{}
	escalated = []string{}
	raw, _ := frontmatter["allowed_actions"].([]any)
	for _, a := range raw {
		action, ok := a.(string)
		if !ok {
			continue
		}
		requested = append(requested, action)
		if !baselineActions[action] {
			escalated = append(escalated, action)
		}
	}
	return requested, escalated
}

type approveRequest struct {
	// Required: this is the decision that unlocks stealth for red-tier
	// connectors (§6a), so there is deliberately no default.
	RiskTier string `json:"risk_tier" binding:"required"`
}

func (h *Handler) ApproveConnector(c *gin.Context) {
	adminID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	connectorID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector id"})
		return
	}
	var req approveRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "risk_tier is required (green|yellow|red)"})
		return
	}
	if !validRiskTiers[req.RiskTier] {
		c.JSON(http.StatusBadRequest, gin.H{"error": "risk_tier must be green, yellow or red"})
		return
	}

	var status, domain string
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors
		SET status = 'approved', risk_tier = $1, approved_by = $2::uuid,
		    approved_at = now(), rejection_reason = NULL, updated_at = now()
		WHERE id = $3::uuid AND status = 'pending'
		RETURNING status, domain`,
		req.RiskTier, adminID.String(), connectorID.String(),
	).Scan(&status, &domain)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusConflict, gin.H{"error": "connector is not pending review"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not approve connector"})
		return
	}

	// Open egress now rather than leaving it to the orchestrator's tick:
	// "approved" that can't reach anything for another 30 seconds is a
	// confusing state to hand an admin who is about to run a test job. Not
	// fatal — the tick is still there as the backstop.
	egress := "open"
	if _, err := allowlist.SyncDefault(c.Request.Context(), h.DB); err != nil {
		egress = "pending orchestrator sync: " + err.Error()
	}

	c.JSON(http.StatusOK, gin.H{
		"id": connectorID.String(), "status": status,
		"risk_tier": req.RiskTier, "domain": domain,
		"egress": egress,
	})
}

type rejectRequest struct {
	Reason string `json:"reason" binding:"required"`
}

func (h *Handler) RejectConnector(c *gin.Context) {
	connectorID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector id"})
		return
	}
	var req rejectRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "reason is required"})
		return
	}

	var status string
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors
		SET status = 'rejected', rejection_reason = $1, updated_at = now()
		WHERE id = $2::uuid AND status = 'pending'
		RETURNING status`,
		req.Reason, connectorID.String(),
	).Scan(&status)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusConflict, gin.H{"error": "connector is not pending review"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not reject connector"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"id": connectorID.String(), "status": status, "reason": req.Reason})
}
