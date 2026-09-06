// Owner-facing lifecycle: settings, forking, deletion, notifications.
//
// The line drawn here matters. Approval (review.go) is about what a
// connector reaches and extracts — selectors, domains, actions, page
// budget. Everything in this file is about how the owner operates their
// own copy: how often it runs, how long their data is kept, whether they
// want to be told, and whether they still want it at all. None of that
// changes what the connector can touch, so none of it goes back to review;
// requiring a re-review for a schedule change would make review noise.
//
// Editing the config itself is the exception, and it is deliberately not
// an edit: forking produces a new draft that has to be approved on its own
// merits, so an approved connector is immutable for as long as it is
// approved.
package handlers

import (
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"

	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
	"github.com/rismanj/agentic-scrapper/gateway/internal/jobs"
	"github.com/rismanj/agentic-scrapper/gateway/internal/plans"
	"github.com/rismanj/agentic-scrapper/gateway/internal/skillmd"
)

type connectorSettings struct {
	// Pointers so "not mentioned" and "set to zero" stay distinguishable —
	// run_every_minutes = 0 means manual, and is a value someone chooses.
	RunEveryMinutes *int  `json:"run_every_minutes"`
	RetentionDays   *int  `json:"retention_days"`
	NotifyOnFinish  *bool `json:"notify_on_finish"`
	CaptureImages   *bool `json:"capture_images"`
}

// UpdateConnector changes operational settings. Never the scrape config.
func (h *Handler) UpdateConnector(c *gin.Context) {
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

	var req connectorSettings
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid settings payload"})
		return
	}
	if req.RunEveryMinutes != nil && (*req.RunEveryMinutes < 0 || *req.RunEveryMinutes > 525600) {
		c.JSON(http.StatusBadRequest, gin.H{"error": "run_every_minutes must be between 0 and 525600"})
		return
	}

	// Cadence and retention are both things a plan sells, so both are
	// checked against it here — and each answers with what would allow it
	// rather than a bare refusal, since this is the moment someone decides
	// whether to upgrade.
	if req.RunEveryMinutes != nil || req.RetentionDays != nil {
		plan, err := plans.ForUser(c.Request.Context(), h.DB, ownerID)
		if err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read plan"})
			return
		}
		if req.RunEveryMinutes != nil {
			if reason := plan.CheckInterval(*req.RunEveryMinutes); reason != "" {
				c.JSON(http.StatusPaymentRequired, gin.H{
					"error": reason, "plan": plan.Code,
					"min_interval_minutes": plan.MinIntervalMinutes,
				})
				return
			}
		}
		if req.RetentionDays != nil {
			if reason := plan.CheckRetention(*req.RetentionDays); reason != "" {
				c.JSON(http.StatusPaymentRequired, gin.H{
					"error": reason, "plan": plan.Code,
					"max_retention_days": plan.MaxRetentionDays,
				})
				return
			}
		}
	}
	var runEvery, retention int
	var notify, captureImages bool
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors SET
			run_every_minutes = COALESCE($1, run_every_minutes),
			retention_days    = COALESCE($2, retention_days),
			notify_on_finish  = COALESCE($3, notify_on_finish),
			capture_images    = COALESCE($4, capture_images),
			updated_at        = now()
		WHERE id = $5::uuid AND owner_id = $6::uuid
		RETURNING run_every_minutes, retention_days, notify_on_finish, capture_images`,
		req.RunEveryMinutes, req.RetentionDays, req.NotifyOnFinish, req.CaptureImages,
		connectorID.String(), ownerID.String(),
	).Scan(&runEvery, &retention, &notify, &captureImages)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not update connector"})
		return
	}

	c.JSON(http.StatusOK, gin.H{
		"id": connectorID.String(), "run_every_minutes": runEvery,
		"retention_days": retention, "notify_on_finish": notify,
		"capture_images": captureImages,
	})
}

// DeleteConnector removes a connector and everything scraped through it.
//
// The cascade is real — jobs, items, embeddings and board placements all go
// — so the count of what will be destroyed is returned to the caller before
// this is ever reached (see ConnectorImpact), and the UI makes the user
// confirm against it. Deleting is the owner's call to make about their own
// data, but not one to make uninformed.
func (h *Handler) DeleteConnector(c *gin.Context) {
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

	tag, err := h.DB.Exec(c.Request.Context(),
		`DELETE FROM connectors WHERE id = $1::uuid AND owner_id = $2::uuid`,
		connectorID.String(), ownerID.String())
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not delete connector"})
		return
	}
	if tag.RowsAffected() == 0 {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	// Stored objects are swept by the same retention pass that handles
	// expiry — the rows are gone, so those objects are already orphaned and
	// nothing can reach them in the meantime.
	c.JSON(http.StatusOK, gin.H{"deleted": connectorID.String()})
}

// ConnectorImpact reports what deleting would destroy, so the confirmation
// can state it rather than warning in the abstract.
func (h *Handler) ConnectorImpact(c *gin.Context) {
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

	var jobs, items, onBoards int
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT
		  (SELECT count(*) FROM jobs  WHERE connector_id = $1::uuid),
		  (SELECT count(*) FROM items WHERE connector_id = $1::uuid),
		  (SELECT count(*) FROM board_items bi
		     JOIN items i ON i.id = bi.item_id
		    WHERE i.connector_id = $1::uuid)
		WHERE EXISTS (
		  SELECT 1 FROM connectors WHERE id = $1::uuid AND owner_id = $2::uuid)`,
		connectorID.String(), ownerID.String(),
	).Scan(&jobs, &items, &onBoards)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read connector"})
		return
	}

	c.JSON(http.StatusOK, gin.H{
		"jobs": jobs, "items": items, "items_on_boards": onBoards,
	})
}

// ForkConnector copies a connector into a fresh draft the caller owns.
//
// This is how an approved connector gets changed: not in place. The
// original keeps running while the fork is edited and reviewed, and the
// fork carries no approval of its own — a config nobody has looked at
// cannot inherit a decision made about a different config.
func (h *Handler) ForkConnector(c *gin.Context) {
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

	var newID, name string
	err = h.DB.QueryRow(c.Request.Context(), `
		INSERT INTO connectors (owner_id, name, domain, raw_skill_md, parsed_config,
		                        status, cloned_from, retention_days)
		SELECT $1::uuid, name || ' (fork)', domain, raw_skill_md, parsed_config,
		       'draft', id, retention_days
		FROM connectors
		WHERE id = $2::uuid AND (owner_id = $1::uuid OR status = 'approved')
		RETURNING id, name`,
		ownerID.String(), sourceID.String(),
	).Scan(&newID, &name)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not fork connector"})
		return
	}

	c.JSON(http.StatusCreated, gin.H{"id": newID, "name": name, "status": "draft"})
}

// SaveConnectorConfig replaces a draft's skill.md.
//
// Drafts only: an approved connector is what the reviewer approved, and
// editing it in place would let any config run under someone else's
// decision. Fork it instead.
func (h *Handler) SaveConnectorConfig(c *gin.Context) {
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

	var req struct {
		SkillMD string `json:"skill_md" binding:"required"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "skill_md is required"})
		return
	}

	// Same parse/validate the create path uses, so an edited config cannot
	// slip past checks a new one would face.
	parsed, parseErr := skillmd.Parse(req.SkillMD)
	if parseErr != nil {
		c.JSON(http.StatusUnprocessableEntity, gin.H{"error": parseErr.Error()})
		return
	}
	configJSON, err := json.Marshal(parsed.Frontmatter)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not encode config"})
		return
	}

	var status string
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors
		SET raw_skill_md = $1, parsed_config = $2::jsonb, name = $3, domain = $4,
		    updated_at = now()
		WHERE id = $5::uuid AND owner_id = $6::uuid AND status IN ('draft', 'rejected')
		RETURNING status`,
		req.SkillMD, configJSON, parsed.Name, parsed.Domain,
		connectorID.String(), ownerID.String(),
	).Scan(&status)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusConflict, gin.H{
			"error": "only a draft can be edited — fork an approved connector to change it",
		})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save connector"})
		return
	}

	c.JSON(http.StatusOK, gin.H{"id": connectorID.String(), "status": status})
}

// --- boards ---------------------------------------------------------------

// DeleteBoard removes the board only. The items stay in the library: they
// were scraped, not created here, and other boards may hold them.
func (h *Handler) DeleteBoard(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	boardID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid board id"})
		return
	}

	tag, err := h.DB.Exec(c.Request.Context(),
		`DELETE FROM boards WHERE id = $1::uuid AND owner_id = $2::uuid`,
		boardID.String(), ownerID.String())
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not delete board"})
		return
	}
	if tag.RowsAffected() == 0 {
		c.JSON(http.StatusNotFound, gin.H{"error": "board not found"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"deleted": boardID.String()})
}

// RenameBoard updates a board's name.
func (h *Handler) RenameBoard(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	boardID, err := uuid.Parse(c.Param("id"))
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid board id"})
		return
	}
	var req struct {
		Name string `json:"name" binding:"required"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "name is required"})
		return
	}

	var name string
	err = h.DB.QueryRow(c.Request.Context(),
		`UPDATE boards SET name = $1, updated_at = now()
		 WHERE id = $2::uuid AND owner_id = $3::uuid RETURNING name`,
		req.Name, boardID.String(), ownerID.String()).Scan(&name)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "board not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not rename board"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"id": boardID.String(), "name": name})
}

// --- notifications --------------------------------------------------------

type notification struct {
	ID        string     `json:"id"`
	Kind      string     `json:"kind"`
	Title     string     `json:"title"`
	Body      string     `json:"body"`
	JobID     *string    `json:"job_id"`
	ReadAt    *time.Time `json:"read_at"`
	CreatedAt time.Time  `json:"created_at"`
}

func (h *Handler) ListNotifications(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT id, kind, title, body, job_id, read_at, created_at
		FROM notifications WHERE user_id = $1::uuid
		ORDER BY created_at DESC LIMIT 50`,
		ownerID.String())
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list notifications"})
		return
	}
	defer rows.Close()

	out := []notification{}
	for rows.Next() {
		var n notification
		if err := rows.Scan(&n.ID, &n.Kind, &n.Title, &n.Body, &n.JobID, &n.ReadAt, &n.CreatedAt); err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read notifications"})
			return
		}
		out = append(out, n)
	}
	c.JSON(http.StatusOK, out)
}

// MarkNotificationsRead marks everything read. One button, because a list
// of fifty finished-job notices is not something anyone triages one by one.
func (h *Handler) MarkNotificationsRead(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	if _, err := h.DB.Exec(c.Request.Context(),
		`UPDATE notifications SET read_at = now() WHERE user_id = $1::uuid AND read_at IS NULL`,
		ownerID.String()); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not mark read"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"ok": true})
}

// --- connector scoping ----------------------------------------------------

const scopeQueue = "scrape.light"
const scopeTask = "tasks.scope_connector"

// ScopeConnectorChange asks the model which of the platform's settings a
// plain-language request maps onto, and what it cannot do at all.
//
// Enqueued rather than answered inline: it is an LLM call, and holding an
// HTTP request open for it would make the editor feel broken on a slow
// model. The result lands on the connector row and the editor polls for it.
func (h *Handler) ScopeConnectorChange(c *gin.Context) {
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
	var req struct {
		Request string `json:"request" binding:"required"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "request is required"})
		return
	}

	var status string
	err = h.DB.QueryRow(c.Request.Context(), `
		UPDATE connectors
		SET scope_status = 'running', scope_request = $1, scope_result = NULL,
		    scope_error = NULL
		WHERE id = $2::uuid AND owner_id = $3::uuid AND status IN ('draft', 'rejected')
		RETURNING scope_status`,
		req.Request, connectorID.String(), ownerID.String(),
	).Scan(&status)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusConflict, gin.H{
			"error": "only a draft can be edited — fork an approved connector first",
		})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not start scoping"})
		return
	}

	if _, err := jobs.EnqueueTask(c.Request.Context(), h.Redis, scopeQueue, scopeTask,
		map[string]any{"connector_id": connectorID.String()}); err != nil {
		_, _ = h.DB.Exec(c.Request.Context(),
			`UPDATE connectors SET scope_status='failed', scope_error=$1 WHERE id=$2::uuid`,
			err.Error(), connectorID.String())
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not enqueue scoping"})
		return
	}

	c.JSON(http.StatusAccepted, gin.H{"status": "running"})
}

// GetConnector returns a connector with its config and any scoping result.
func (h *Handler) GetConnector(c *gin.Context) {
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

	var (
		name, domain, status, skillMD string
		riskTier, scopeStatus         *string
		scopeError                    *string
		scopeResult                   []byte
		runEvery, retention           int
		notify                        bool
	)
	err = h.DB.QueryRow(c.Request.Context(), `
		SELECT name, domain, status, raw_skill_md, risk_tier,
		       scope_status, scope_result, scope_error,
		       run_every_minutes, retention_days, notify_on_finish
		FROM connectors WHERE id = $1::uuid AND owner_id = $2::uuid`,
		connectorID.String(), ownerID.String(),
	).Scan(&name, &domain, &status, &skillMD, &riskTier,
		&scopeStatus, &scopeResult, &scopeError,
		&runEvery, &retention, &notify)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "connector not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load connector"})
		return
	}

	out := gin.H{
		"id": connectorID.String(), "name": name, "domain": domain,
		"status": status, "skill_md": skillMD, "risk_tier": riskTier,
		"scope_status": scopeStatus, "scope_error": scopeError,
		"run_every_minutes": runEvery, "retention_days": retention,
		"notify_on_finish": notify,
	}
	if len(scopeResult) > 0 {
		var parsed any
		if err := json.Unmarshal(scopeResult, &parsed); err == nil {
			out["scope_result"] = parsed
		}
	}
	c.JSON(http.StatusOK, out)
}

// --- plans ----------------------------------------------------------------

// ListPlans is the pricing page: what each tier costs and what it unlocks.
func (h *Handler) ListPlans(c *gin.Context) {
	all, err := plans.All(c.Request.Context(), h.DB)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list plans"})
		return
	}
	c.JSON(http.StatusOK, all)
}

// Me returns the caller's plan, so the UI can show which schedule options
// are available and which need an upgrade — rather than offering all of
// them and rejecting on save.
func (h *Handler) Me(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	plan, err := plans.ForUser(c.Request.Context(), h.DB, ownerID)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read plan"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"plan": plan})
}

// ChangePlan moves the caller onto a plan.
//
// There is no payment provider wired up, so this grants the plan outright
// — it is the entitlement half of billing, not the charging half. Whatever
// takes payment later calls this after the money clears; it must not
// become the thing a user can call to award themselves a tier.
func (h *Handler) ChangePlan(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	var req struct {
		Code string `json:"code" binding:"required"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "code is required"})
		return
	}

	plan, err := plans.Assign(c.Request.Context(), h.DB, ownerID, req.Code)
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return
	}
	c.JSON(http.StatusOK, gin.H{"plan": plan})
}

// --- usage ----------------------------------------------------------------

// Usage is what this account has used against what its plan allows.
//
// Every figure here is measured, not modelled. A dashboard that shows a
// number nobody computed is worse than one that shows fewer numbers: the
// whole reason to look is to find out whether you are about to hit
// something, and a decorative gauge answers that wrongly.
func (h *Handler) Usage(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	plan, err := plans.ForUser(c.Request.Context(), h.DB, ownerID)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read plan"})
		return
	}

	var storageUsed int64
	var runningJobs, jobsLastHour, sources, unhealthy, items, observations int
	if err := h.DB.QueryRow(c.Request.Context(), `
		SELECT
		  (SELECT COALESCE(SUM(size_bytes), 0) FROM items WHERE owner_id = $1::uuid),
		  (SELECT count(*) FROM jobs WHERE owner_id = $1::uuid AND state IN ('queued','running')),
		  (SELECT count(*) FROM jobs WHERE owner_id = $1::uuid AND enqueued_at > now() - interval '1 hour'),
		  (SELECT count(*) FROM connectors WHERE owner_id = $1::uuid AND status = 'approved'),
		  (SELECT count(*) FROM connectors WHERE owner_id = $1::uuid AND status = 'approved'
		     AND health IN ('degraded','broken')),
		  (SELECT count(*) FROM items WHERE owner_id = $1::uuid),
		  (SELECT count(*) FROM observations WHERE owner_id = $1::uuid)`,
		ownerID.String(),
	).Scan(&storageUsed, &runningJobs, &jobsLastHour, &sources, &unhealthy, &items, &observations); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not read usage"})
		return
	}

	c.JSON(http.StatusOK, gin.H{
		"plan": plan,
		"storage": gin.H{
			"used_bytes": storageUsed, "cap_bytes": plan.StorageBytesCap,
		},
		"concurrent_jobs": gin.H{"used": runningJobs, "cap": plan.MaxConcurrentJobs},
		"jobs_this_hour":  gin.H{"used": jobsLastHour, "cap": plan.JobsPerHour},
		"sources":         gin.H{"approved": sources, "needs_attention": unhealthy},
		// Observations outlive the images they came from, so these two
		// diverge — and that difference is the point of the retention split,
		// not a discrepancy.
		"items":        items,
		"observations": observations,
		// Per-run sandbox memory. A fixed cap rather than live consumption:
		// the container is gone by the time anyone reads this, and a gauge
		// reporting 0 MB for a finished run tells you nothing.
		"sandbox_memory": sandboxMemoryLimit(),
	})
}

// Mirrors SANDBOX_MEMORY_LIMIT given to the runner. Read from the same env
// var so the two cannot disagree about what a job is actually given.
func sandboxMemoryLimit() string {
	if v := os.Getenv("SANDBOX_MEMORY_LIMIT"); v != "" {
		return v
	}
	return "2g"
}
