package handlers

import (
	"encoding/json"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/skillmd"
)

type createConnectorRequest struct {
	RawSkillMD string `json:"raw_skill_md" binding:"required"`
}

func (h *Handler) CreateConnector(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	var req createConnectorRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return
	}

	parsed, err := skillmd.Parse(req.RawSkillMD)
	if err != nil {
		c.JSON(http.StatusUnprocessableEntity, gin.H{"error": err.Error()})
		return
	}

	configJSON, err := json.Marshal(parsed.Frontmatter)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not encode parsed config"})
		return
	}

	var id, status string
	err = h.DB.QueryRow(c.Request.Context(), `
		INSERT INTO connectors (owner_id, name, domain, raw_skill_md, parsed_config)
		VALUES ($1::uuid, $2, $3, $4, $5::jsonb)
		RETURNING id, status`,
		ownerID.String(), parsed.Name, parsed.Domain, req.RawSkillMD, configJSON,
	).Scan(&id, &status)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save connector"})
		return
	}

	c.JSON(http.StatusCreated, gin.H{
		"id":     id,
		"name":   parsed.Name,
		"domain": parsed.Domain,
		"status": status,
	})
}

func (h *Handler) ListConnectors(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT id, name, domain, status, risk_tier, created_at
		FROM connectors WHERE owner_id = $1::uuid ORDER BY created_at DESC`,
		ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list connectors"})
		return
	}
	defer rows.Close()

	type connectorSummary struct {
		ID        string    `json:"id"`
		Name      string    `json:"name"`
		Domain    string    `json:"domain"`
		Status    string    `json:"status"`
		RiskTier  *string   `json:"risk_tier"`
		CreatedAt time.Time `json:"created_at"`
	}

	out := []connectorSummary{}
	for rows.Next() {
		var row connectorSummary
		if err := rows.Scan(&row.ID, &row.Name, &row.Domain, &row.Status, &row.RiskTier, &row.CreatedAt); err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read connectors"})
			return
		}
		out = append(out, row)
	}

	c.JSON(http.StatusOK, out)
}
