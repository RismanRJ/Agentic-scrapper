package handlers

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"

	"github.com/rismanj/agentic-scrapper/gateway/internal/allowlist"
	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/jobs"
)

const probeQueue = "scrape.light"
const probeTask = "tasks.probe_connector"

// Probing makes us fetch a URL nobody has approved. That's unavoidable for a
// connector builder, so it's bounded instead: a user can only have so many
// probes inside the grant window.
const maxProbesPerWindow = 10
const probeWindow = 15 * time.Minute

type probeRequest struct {
	URL         string `json:"url" binding:"required"`
	Description string `json:"description" binding:"required"`
}

// CreateProbe kicks off the connector builder (§2a).
func (h *Handler) CreateProbe(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	var req probeRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "url and description are required"})
		return
	}

	parsed, err := url.Parse(req.URL)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Hostname() == "" {
		c.JSON(http.StatusBadRequest, gin.H{"error": "url must be an absolute http(s) URL"})
		return
	}

	var recent int
	if err := h.DB.QueryRow(c.Request.Context(), `
		SELECT count(*) FROM connector_probes
		WHERE owner_id = $1::uuid AND created_at > now() - $2::interval`,
		ownerID.String(), fmt.Sprintf("%d seconds", int(probeWindow.Seconds())),
	).Scan(&recent); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not check probe quota"})
		return
	}
	if recent >= maxProbesPerWindow {
		c.JSON(http.StatusTooManyRequests, gin.H{
			"error": fmt.Sprintf("probe limit reached (%d per %s)", maxProbesPerWindow, probeWindow),
		})
		return
	}

	var probeID string
	if err := h.DB.QueryRow(c.Request.Context(), `
		INSERT INTO connector_probes (owner_id, url, domain, description)
		VALUES ($1::uuid, $2, $3, $4) RETURNING id`,
		ownerID.String(), req.URL, parsed.Hostname(), req.Description,
	).Scan(&probeID); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not create probe"})
		return
	}

	// The grant has to reach squid before the job starts, not on the
	// orchestrator's next tick — the probe would race that tick and die on a
	// proxy 403 that looks nothing like "your domain isn't approved yet".
	if _, err := allowlist.SyncDefault(c.Request.Context(), h.DB); err != nil {
		_, _ = h.DB.Exec(c.Request.Context(),
			`UPDATE connector_probes SET status='failed', error=$1, finished_at=now() WHERE id=$2::uuid`,
			"egress allowlist sync failed: "+err.Error(), probeID)
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not open egress for this domain"})
		return
	}

	if _, err := jobs.EnqueueTask(c.Request.Context(), h.Redis, probeQueue, probeTask,
		map[string]any{"probe_id": probeID}); err != nil {
		_, _ = h.DB.Exec(c.Request.Context(),
			`UPDATE connector_probes SET status='failed', error=$1, finished_at=now() WHERE id=$2::uuid`,
			err.Error(), probeID)
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not enqueue probe"})
		return
	}

	c.JSON(http.StatusAccepted, gin.H{
		"id":     probeID,
		"status": "pending",
		"note":   "probing; poll this id for the preview",
	})
}

// GetProbe returns the proposal and its sample records for confirmation.
func (h *Handler) GetProbe(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	probeID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid probe id"})
		return
	}

	var status, probeURL string
	var skillMD, probeErr *string
	var samplesRaw []byte
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT status, url, proposed_skill_md, error, sample_items
		FROM connector_probes WHERE id = $1::uuid AND owner_id = $2::uuid`,
		probeID.String(), ownerID.String(),
	).Scan(&status, &probeURL, &skillMD, &probeErr, &samplesRaw)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "probe not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load probe"})
		return
	}

	var samples []map[string]any
	_ = json.Unmarshal(samplesRaw, &samples)

	out := gin.H{"id": probeID.String(), "status": status, "url": probeURL, "sample_items": samples}
	if probeErr != nil {
		out["error"] = *probeErr
	}
	// The generated skill.md is returned for the power-user path, but the UI
	// confirms sample_items — nobody should have to read YAML to say yes.
	if skillMD != nil {
		out["proposed_skill_md"] = *skillMD
	}
	c.JSON(http.StatusOK, out)
}

// AcceptProbe turns a confirmed proposal into a real connector, in draft.
// It does NOT approve anything: generation never bypasses review (§6b).
func (h *Handler) AcceptProbe(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	probeID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid probe id"})
		return
	}

	var skillMD *string
	var status string
	var apiSample []byte
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT status, proposed_skill_md, api_sample FROM connector_probes
		WHERE id = $1::uuid AND owner_id = $2::uuid`,
		probeID.String(), ownerID.String(),
	).Scan(&status, &skillMD, &apiSample)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "probe not found"})
		return
	}
	if err != nil || status != "succeeded" || skillMD == nil {
		c.JSON(http.StatusConflict, gin.H{"error": "probe has no successful proposal to accept"})
		return
	}

	connectorID := h.createConnectorFromSkillMD(c, ownerID, *skillMD)

	// The page's own API response, carried onto the connector it produced so
	// the editor can later answer "also capture the category" for a field
	// the markup never showed. Best-effort: a connector without it still
	// works, it just has less to offer when someone asks for something new.
	if connectorID != "" && len(apiSample) > 0 {
		_, _ = h.DB.Exec(c.Request.Context(),
			`UPDATE connectors SET api_sample = $1::jsonb WHERE id = $2::uuid`,
			apiSample, connectorID)
	}
}

type libraryRow struct {
	ID       string  `json:"id"`
	Name     string  `json:"name"`
	Domain   string  `json:"domain"`
	RiskTier *string `json:"risk_tier"`
}

// ListLibrary returns the curated set: connectors an admin already vetted,
// so a user can start from vetted work instead of rebuilding it (§6b).
func (h *Handler) ListLibrary(c *gin.Context) {
	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT id, name, domain, risk_tier FROM connectors
		WHERE status = 'approved' ORDER BY name`)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list library"})
		return
	}
	defer rows.Close()

	out := []libraryRow{}
	for rows.Next() {
		var r libraryRow
		if err := rows.Scan(&r.ID, &r.Name, &r.Domain, &r.RiskTier); err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read library"})
			return
		}
		out = append(out, r)
	}
	c.JSON(http.StatusOK, out)
}

// CloneFromLibrary copies a vetted connector into the caller's account,
// ready to run.
//
// The copy inherits `approved` and the source's risk tier rather than going
// back through review. Risk tier describes the target site and what the
// connector does (§6a: green=static, yellow=JS, red=evasion) — it is not a
// property of who owns the copy. An unmodified clone of an already-approved
// config, on a domain already in the allowlist, has nothing left for a
// reviewer to assess, so requiring one is friction with no security gain.
//
// What still holds: the source must be approved, the copy records its
// lineage in cloned_from, and per-user quotas apply to running it as
// normal. Editing a clone should send it back to review — there is no edit
// endpoint yet, and cloned_from is what that will key off.
func (h *Handler) CloneFromLibrary(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	sourceID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid connector id"})
		return
	}

	var skillMD, name, domain string
	var riskTier *string
	var configJSON []byte
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT raw_skill_md, name, domain, risk_tier, parsed_config
		FROM connectors WHERE id = $1::uuid AND status = 'approved'`,
		sourceID.String(),
	).Scan(&skillMD, &name, &domain, &riskTier, &configJSON)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found in the library"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load connector"})
		return
	}

	var id string
	err = h.DB.QueryRow(c.Request.Context(), `
		INSERT INTO connectors (owner_id, name, domain, raw_skill_md, parsed_config,
		                        status, risk_tier, approved_at, cloned_from)
		VALUES ($1::uuid, $2, $3, $4, $5::jsonb, 'approved', $6, now(), $7::uuid)
		RETURNING id`,
		ownerID.String(), name, domain, skillMD, configJSON, riskTier, sourceID.String(),
	).Scan(&id)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not clone connector"})
		return
	}

	c.JSON(http.StatusCreated, gin.H{
		"id": id, "name": name, "domain": domain,
		"status": "approved", "risk_tier": riskTier,
	})
}
