// The runner service: the only thing in the system with Docker socket
// access. Exposes one internal endpoint (POST /run) that the Celery worker
// calls over plain HTTP — no new queue/protocol needed since Celery task
// execution is already synchronous and both sides already have an HTTP
// client. Not reachable from outside the `backend` docker network (no
// published port).
package main

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/google/uuid"

	"github.com/rismanj/agentic-scrapper/gateway/internal/sandboxrun"
)

func main() {
	cfg := sandboxrun.Config{
		Image:           mustEnv("SCRAPER_IMAGE"),
		Network:         envOr("SANDBOX_NETWORK", "sandbox"),
		HostSeccompPath: mustEnv("HOST_SECCOMP_PATH"),
		MemoryLimit:     envOr("SANDBOX_MEMORY_LIMIT", "256m"),
		CPULimit:        envOr("SANDBOX_CPU_LIMIT", "0.5"),
		PidsLimit:       envIntOr("SANDBOX_PIDS_LIMIT", 128),
		Timeout:         time.Duration(envIntOr("SANDBOX_JOB_TIMEOUT_SECONDS", 60)) * time.Second,
		ProxyURL:        envOr("SANDBOX_PROXY_URL", "http://egress-proxy:3128"),
		NoProxy:         envOr("NO_PROXY", "postgres,redis,minio,localhost,127.0.0.1"),
	}
	port := envOr("PORT", "8090")

	mux := http.NewServeMux()
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"status":"ok"}`))
	})
	mux.HandleFunc("/run", func(w http.ResponseWriter, r *http.Request) {
		handleRun(cfg, w, r)
	})

	log.Printf("runner: listening on :%s (image=%s network=%s timeout=%s)", port, cfg.Image, cfg.Network, cfg.Timeout)
	log.Fatal(http.ListenAndServe(":"+port, mux))
}

type runRequest struct {
	JobID      string `json:"job_id"`
	RawSkillMD string `json:"raw_skill_md"`
	Tier       int    `json:"tier"`
	// Admin-assigned connector risk tier (§6a). Only "red" unlocks the
	// engine's stealth mode inside the sandbox; the ladder must never
	// escalate a connector into evasion on its own.
	RiskTier string `json:"risk_tier"`
	// Connector-builder probe (§2a): return the page instead of extracting.
	ReturnRawHTML bool `json:"return_raw_html"`
	// Whether to download images. Defaults to true when absent so an older
	// caller keeps the behaviour it had.
	CaptureImages *bool `json:"capture_images"`
}

func handleRun(cfg sandboxrun.Config, w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	var req runRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return
	}
	if _, err := uuid.Parse(req.JobID); err != nil {
		http.Error(w, "job_id must be a uuid", http.StatusBadRequest)
		return
	}
	if req.Tier != 1 {
		http.Error(w, "only tier 1 is implemented", http.StatusNotImplemented)
		return
	}

	captureImages := req.CaptureImages == nil || *req.CaptureImages
	specJSON, err := json.Marshal(map[string]any{
		"raw_skill_md":    req.RawSkillMD,
		"tier":            req.Tier,
		"risk_tier":       req.RiskTier,
		"return_raw_html": req.ReturnRawHTML,
		"capture_images":  captureImages,
	})
	if err != nil {
		http.Error(w, "could not build job spec", http.StatusInternalServerError)
		return
	}

	// Slightly longer than the sandbox's own timeout so the process-level
	// deadline never fires before sandboxrun's own docker-wait timeout does.
	ctx, cancel := context.WithTimeout(r.Context(), cfg.Timeout+10*time.Second)
	defer cancel()

	result, err := sandboxrun.Run(ctx, cfg, req.JobID, string(specJSON))
	if err != nil {
		log.Printf("run job %s: %v", req.JobID, err)
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}

	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(result)
}

func mustEnv(key string) string {
	v := os.Getenv(key)
	if v == "" {
		log.Fatalf("%s is required", key)
	}
	return v
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func envIntOr(key string, fallback int) int {
	v := os.Getenv(key)
	if v == "" {
		return fallback
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return fallback
	}
	return n
}
