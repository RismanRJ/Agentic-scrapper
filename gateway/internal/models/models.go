package models

import (
	"time"

	"github.com/google/uuid"
)

type User struct {
	ID           uuid.UUID `json:"id"`
	Email        string    `json:"email"`
	PasswordHash string    `json:"-"`
	Role         string    `json:"role"`
	CreatedAt    time.Time `json:"created_at"`
}

type Connector struct {
	ID           uuid.UUID `json:"id"`
	OwnerID      uuid.UUID `json:"owner_id"`
	Name         string    `json:"name"`
	Domain       string    `json:"domain"`
	RawSkillMD   string    `json:"raw_skill_md"`
	ParsedConfig []byte    `json:"parsed_config"` // raw JSON, deep-validated by the Python parser (worker/connector) at dry-run/scrape time
	RiskTier     *string   `json:"risk_tier,omitempty"`
	Status       string    `json:"status"`
	CreatedAt    time.Time `json:"created_at"`
	UpdatedAt    time.Time `json:"updated_at"`
}
