package handlers

import (
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"

	"github.com/rismanj/agentic-scrapper/gateway/internal/auth"
)

type itemRow struct {
	ID       string         `json:"id"`
	Fields   map[string]any `json:"fields"`
	ImageURL string         `json:"image_url"` // presigned, from our stored copy
	Palette  []string       `json:"palette"`
	Source   string         `json:"source_url"`
	// Canvas transform; only meaningful for items already on a board.
	X        float64 `json:"x"`
	Y        float64 `json:"y"`
	Scale    float64 `json:"scale"`
	Rotation float64 `json:"rotation"`
	ZIndex   int     `json:"z_index"`
}

// ListItems returns the caller's scraped records — the pool a board is built
// from. Flagged records are withheld (§4b): moderation gates visibility.
func (h *Handler) ListItems(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT id, fields, COALESCE(storage_path, ''), palette, COALESCE(source_url, '')
		FROM items
		WHERE owner_id = $1::uuid AND moderation_verdict <> 'flagged'
		ORDER BY scraped_at DESC
		LIMIT 300`,
		ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list items"})
		return
	}
	defer rows.Close()

	c.JSON(http.StatusOK, h.scanItems(c, rows))
}

func (h *Handler) scanItems(c *gin.Context, rows pgx.Rows) []itemRow {
	out := []itemRow{}
	for rows.Next() {
		var (
			id, storagePath, sourceURL string
			fieldsRaw, paletteRaw      []byte
		)
		if err := rows.Scan(&id, &fieldsRaw, &storagePath, &paletteRaw, &sourceURL); err != nil {
			continue
		}
		out = append(out, h.buildItem(c, id, fieldsRaw, paletteRaw, storagePath, sourceURL))
	}
	return out
}

func (h *Handler) buildItem(c *gin.Context, id string, fieldsRaw, paletteRaw []byte, storagePath, sourceURL string) itemRow {
	item := itemRow{ID: id, Source: sourceURL, Scale: 1}
	_ = json.Unmarshal(fieldsRaw, &item.Fields)
	_ = json.Unmarshal(paletteRaw, &item.Palette)

	if storagePath != "" && h.Storage != nil {
		if signed, err := h.Storage.PresignedURL(c.Request.Context(), storagePath); err == nil {
			item.ImageURL = signed
		}
	}
	return item
}

type boardRow struct {
	ID        string    `json:"id"`
	Name      string    `json:"name"`
	CreatedAt time.Time `json:"created_at"`
	ItemCount int       `json:"item_count"`
}

func (h *Handler) ListBoards(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT b.id, b.name, b.created_at, count(bi.id)
		FROM boards b LEFT JOIN board_items bi ON bi.board_id = b.id
		WHERE b.owner_id = $1::uuid
		GROUP BY b.id ORDER BY b.created_at DESC`,
		ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not list boards"})
		return
	}
	defer rows.Close()

	out := []boardRow{}
	for rows.Next() {
		var b boardRow
		if err := rows.Scan(&b.ID, &b.Name, &b.CreatedAt, &b.ItemCount); err != nil {
			continue
		}
		out = append(out, b)
	}
	c.JSON(http.StatusOK, out)
}

type createBoardRequest struct {
	Name string `json:"name" binding:"required"`
}

func (h *Handler) CreateBoard(c *gin.Context) {
	ownerID, ok := auth.UserID(c)
	if !ok {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "not authenticated"})
		return
	}
	var req createBoardRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "name is required"})
		return
	}

	var id string
	if err := h.DB.QueryRow(c.Request.Context(),
		`INSERT INTO boards (owner_id, name) VALUES ($1::uuid, $2) RETURNING id`,
		ownerID.String(), req.Name,
	).Scan(&id); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not create board"})
		return
	}
	c.JSON(http.StatusCreated, gin.H{"id": id, "name": req.Name})
}

// GetBoard returns the board plus every item on it, with its transform.
func (h *Handler) GetBoard(c *gin.Context) {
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

	var name string
	err = h.DB.QueryRow(c.Request.Context(),
		`SELECT name FROM boards WHERE id = $1::uuid AND owner_id = $2::uuid`,
		boardID.String(), ownerID.String(),
	).Scan(&name)
	if errors.Is(err, pgx.ErrNoRows) {
		c.JSON(http.StatusNotFound, gin.H{"error": "board not found"})
		return
	}
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load board"})
		return
	}

	rows, err := h.DB.Query(c.Request.Context(), `
		SELECT i.id, i.fields, COALESCE(i.storage_path, ''), i.palette,
		       COALESCE(i.source_url, ''), bi.x, bi.y, bi.scale, bi.rotation, bi.z_index
		FROM board_items bi JOIN items i ON i.id = bi.item_id
		WHERE bi.board_id = $1::uuid AND i.moderation_verdict <> 'flagged'
		ORDER BY bi.z_index`,
		boardID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not load board items"})
		return
	}
	defer rows.Close()

	items := []itemRow{}
	for rows.Next() {
		var (
			id, storagePath, sourceURL string
			fieldsRaw, paletteRaw      []byte
			x, y, scale, rotation      float64
			zIndex                     int
		)
		if err := rows.Scan(&id, &fieldsRaw, &storagePath, &paletteRaw, &sourceURL,
			&x, &y, &scale, &rotation, &zIndex); err != nil {
			continue
		}
		item := h.buildItem(c, id, fieldsRaw, paletteRaw, storagePath, sourceURL)
		item.X, item.Y, item.Scale, item.Rotation, item.ZIndex = x, y, scale, rotation, zIndex
		items = append(items, item)
	}

	c.JSON(http.StatusOK, gin.H{"id": boardID.String(), "name": name, "items": items})
}

type layoutItem struct {
	ItemID   string  `json:"item_id"`
	X        float64 `json:"x"`
	Y        float64 `json:"y"`
	Scale    float64 `json:"scale"`
	Rotation float64 `json:"rotation"`
	ZIndex   int     `json:"z_index"`
}

type saveLayoutRequest struct {
	Items []layoutItem `json:"items"`
}

// SaveLayout replaces the board's contents with what the canvas currently
// shows. A whole-board replace rather than per-item diffing: the canvas is
// the source of truth while it's open, and autosave fires often enough that
// reconciling adds complexity for no visible gain.
func (h *Handler) SaveLayout(c *gin.Context) {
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
	var req saveLayoutRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "invalid layout payload"})
		return
	}

	var owned bool
	if err := h.DB.QueryRow(c.Request.Context(),
		`SELECT true FROM boards WHERE id = $1::uuid AND owner_id = $2::uuid`,
		boardID.String(), ownerID.String(),
	).Scan(&owned); err != nil {
		c.JSON(http.StatusNotFound, gin.H{"error": "board not found"})
		return
	}

	tx, err := h.DB.Begin(c.Request.Context())
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save layout"})
		return
	}
	defer func() { _ = tx.Rollback(c.Request.Context()) }()

	if _, err := tx.Exec(c.Request.Context(),
		`DELETE FROM board_items WHERE board_id = $1::uuid`, boardID.String()); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save layout"})
		return
	}

	saved := 0
	for _, it := range req.Items {
		// Ownership is enforced in the INSERT itself: an item id belonging
		// to someone else simply matches no row, so a crafted payload can't
		// pull another user's records onto a board.
		tag, err := tx.Exec(c.Request.Context(), `
			INSERT INTO board_items (board_id, item_id, x, y, scale, rotation, z_index)
			SELECT $1::uuid, i.id, $3, $4, $5, $6, $7
			FROM items i WHERE i.id = $2::uuid AND i.owner_id = $8::uuid
			ON CONFLICT (board_id, item_id) DO UPDATE
			SET x = EXCLUDED.x, y = EXCLUDED.y, scale = EXCLUDED.scale,
			    rotation = EXCLUDED.rotation, z_index = EXCLUDED.z_index`,
			boardID.String(), it.ItemID, it.X, it.Y, it.Scale, it.Rotation, it.ZIndex,
			ownerID.String(),
		)
		if err != nil {
			c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save layout"})
			return
		}
		saved += int(tag.RowsAffected())
	}

	// Retention expires boards by updated_at, so this is what keeps a board
	// someone is actively arranging from ageing out from under them.
	if _, err := tx.Exec(c.Request.Context(),
		`UPDATE boards SET updated_at = now() WHERE id = $1::uuid`, boardID.String()); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save layout"})
		return
	}

	if err := tx.Commit(c.Request.Context()); err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not save layout"})
		return
	}
	// Rows actually written, not rows requested: an item the caller doesn't
	// own is silently skipped above, and reporting it as saved would be a lie.
	c.JSON(http.StatusOK, gin.H{"saved": saved, "requested": len(req.Items)})
}

// ArrangeBoard returns the board's item ids ordered by visual/semantic
// similarity, so laying them out in that order groups like with like (§8).
//
// Orders everything by distance to a single anchor — one pgvector query, and
// the HNSW index does the work. A greedy nearest-neighbour chain would group
// more tightly; worth it only if anchor-ordering looks wrong in practice.
func (h *Handler) ArrangeBoard(c *gin.Context) {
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

	rows, err := h.DB.Query(c.Request.Context(), `
		WITH board AS (
		  SELECT i.id, e.embedding
		  FROM board_items bi
		  JOIN items i ON i.id = bi.item_id
		  JOIN item_embeddings e ON e.item_id = i.id
		  JOIN boards b ON b.id = bi.board_id
		  WHERE bi.board_id = $1::uuid AND b.owner_id = $2::uuid
		),
		anchor AS (SELECT embedding FROM board LIMIT 1)
		SELECT board.id FROM board, anchor
		ORDER BY board.embedding <=> anchor.embedding`,
		boardID.String(), ownerID.String(),
	)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "could not arrange board"})
		return
	}
	defer rows.Close()

	order := []string{}
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			continue
		}
		order = append(order, id)
	}
	// Items still awaiting ML enrichment have no embedding and simply keep
	// their current position rather than being dropped from the board.
	c.JSON(http.StatusOK, gin.H{"order": order})
}
