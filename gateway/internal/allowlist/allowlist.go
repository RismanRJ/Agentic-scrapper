// Package allowlist regenerates the egress proxy's domain allowlist from
// the set of approved connectors (§6, §6b).
//
// Deferred during Phase 3 because nothing could approve a connector yet;
// the approval flow is that missing trigger. Until now the allowlist was
// hand-edited, which meant approving a connector didn't actually let it
// reach anything.
package allowlist

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Squid FATALs at startup on redundant dstdomain entries — listing both
// ".example.com" and ".sub.example.com" aborts with "is a subdomain of".
// So entries are emitted in dotted form only, with any domain already
// covered by a broader one collapsed away.
const header = `# GENERATED — do not edit by hand.
# Rebuilt from approved connectors by the orchestrator; manual edits are
# overwritten. Dotted form only, parent domains collapse their children
# (squid rejects redundant entries).
`

// Keeps squid's dstdomain ACL non-empty, which it also refuses to start with.
const placeholder = ".invalid"

// Build renders the allowlist file contents for a set of domains.
func Build(domains []string) string {
	var sb strings.Builder
	sb.WriteString(header)
	for _, d := range Collapse(domains) {
		sb.WriteString(d + "\n")
	}
	return sb.String()
}

// Collapse normalizes to dotted form, dedupes, and drops any domain already
// covered by a broader entry.
func Collapse(domains []string) []string {
	normalized := map[string]bool{}
	for _, d := range domains {
		d = strings.ToLower(strings.TrimSpace(d))
		d = strings.TrimPrefix(d, ".")
		if d == "" {
			continue
		}
		normalized["."+d] = true
	}
	if len(normalized) == 0 {
		return []string{placeholder}
	}

	// Shortest first, so a parent is always seen before its children.
	unique := make([]string, 0, len(normalized))
	for d := range normalized {
		unique = append(unique, d)
	}
	sort.Slice(unique, func(i, j int) bool {
		if len(unique[i]) != len(unique[j]) {
			return len(unique[i]) < len(unique[j])
		}
		return unique[i] < unique[j]
	})

	kept := []string{}
	for _, d := range unique {
		covered := false
		for _, k := range kept {
			// ".example.com" covers ".sub.example.com"
			if strings.HasSuffix(d, k) {
				covered = true
				break
			}
		}
		if !covered {
			kept = append(kept, d)
		}
	}
	sort.Strings(kept)
	return kept
}

// ProbeGrantTTL is how long a probe's domain stays reachable from the
// sandbox. Long enough to run the probe and let the user look at the
// preview; short enough that a URL someone pasted once doesn't stay
// permanently scrapable.
const ProbeGrantTTL = 15 * time.Minute

// ApprovedDomains reads the domains the allowlist should currently contain:
// every approved connector, plus domains from probes still inside their TTL.
//
// The probe grant is the deliberate hole in an otherwise admin-controlled
// gate — building a connector means fetching a page nobody has approved yet,
// so there is no way around it. What keeps it safe is that it doesn't touch
// the protections that actually matter: squid still refuses every private,
// loopback and link-local destination unconditionally, and the sandbox still
// has no route to any internal service. The worst a probe can do is make us
// fetch a public page, which is what scraping is.
func ApprovedDomains(ctx context.Context, db *pgxpool.Pool) ([]string, error) {
	rows, err := db.Query(ctx, `
		SELECT DISTINCT domain FROM connectors WHERE status = 'approved'
		UNION
		-- A record's images and its listing API usually live on hosts the
		-- page itself doesn't. Approving a connector has to open those too,
		-- or it scrapes to records with no pictures. They are part of the
		-- config the admin approved, not something the runtime invented.
		SELECT DISTINCT jsonb_array_elements_text(parsed_config -> 'extra_domains')
		FROM connectors
		WHERE status = 'approved'
		  AND jsonb_typeof(parsed_config -> 'extra_domains') = 'array'
		UNION
		SELECT DISTINCT domain FROM connector_probes WHERE created_at > now() - $1::interval`,
		fmt.Sprintf("%d seconds", int(ProbeGrantTTL.Seconds())),
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	domains := []string{}
	for rows.Next() {
		var d string
		if err := rows.Scan(&d); err != nil {
			return nil, err
		}
		domains = append(domains, d)
	}
	return domains, rows.Err()
}

// lastReloaded is the content squid was last successfully reconfigured with.
//
// Deliberately NOT "does the file on disk match": the file can be current
// while squid is stale — a previous run that wrote the file and then failed
// to reload leaves exactly that state, and a disk-only check would never
// retry. Empty at startup, so the first sync of a process always reloads,
// which self-heals a crash mid-sync.
var lastReloaded string

// Guards lastReloaded and the write/reload pair. Sync used to be called
// only from the orchestrator's single loop; the probe handler now calls it
// too, and Gin serves handlers concurrently.
var mu sync.Mutex

// Defaults for the two knobs, owned here so the orchestrator loop and the
// probe handler cannot drift apart on where the allowlist lives.
func Path() string {
	return envOr("ALLOWLIST_PATH", "sandbox/egress/allowlist.txt")
}

func Container() string {
	return envOr("EGRESS_PROXY_CONTAINER", "agentic-scrapper-egress-proxy-1")
}

// SyncDefault is Sync against the configured path and container.
func SyncDefault(ctx context.Context, db *pgxpool.Pool) (bool, error) {
	return Sync(ctx, db, Path(), Container())
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

// upToDate reports whether squid already has this exact content.
//
// Both halves are load-bearing. Memory alone is wrong because two processes
// write this file (the api on probe/approval, the orchestrator on its
// tick) and the other one may have rewritten it since — a grant expires,
// the orchestrator drops it, then a new grant produces content identical to
// what this process last reloaded; memory says "nothing to do" while the
// file still lacks the domain, and the probe dies on a proxy 403. Disk
// alone is wrong too: a run that wrote the file and then failed to reload
// leaves disk current and squid stale, and nothing would ever retry.
func upToDate(desired, path string) bool {
	if desired != lastReloaded {
		return false
	}
	current, err := os.ReadFile(path)
	return err == nil && string(current) == desired
}

// Sync regenerates the allowlist from approved connectors and makes squid
// re-read it. Returns whether anything changed.
func Sync(ctx context.Context, db *pgxpool.Pool, path, container string) (bool, error) {
	mu.Lock()
	defer mu.Unlock()

	// Checked first, before the query: a bad path is a misconfiguration, and
	// it should fail loudly on every call rather than only on the calls that
	// happen to change something.
	//
	// Deliberately does NOT create the directory. This path must be the file
	// squid bind-mounts; a relative default resolved against the wrong CWD
	// used to have MkdirAll build a parallel tree, write the correct content
	// into it, and then reconfigure squid — which re-read the real file and
	// reported success. Grants silently never landed, and nothing said so.
	if _, err := os.Stat(filepath.Dir(path)); err != nil {
		return false, fmt.Errorf("allowlist directory %s: %w", filepath.Dir(path), err)
	}

	domains, err := ApprovedDomains(ctx, db)
	if err != nil {
		return false, err
	}
	desired := Build(domains)

	// Two processes write this file now (the api on probe/approval, the
	// orchestrator on its tick), so "I last reloaded exactly this" is no
	// longer sufficient on its own — the other process may have rewritten
	// the file since. Skip only when memory AND disk both already agree.
	//
	// The failure this prevents: a grant expires, the orchestrator drops it
	// from the file, then a new grant produces content identical to what
	// this process last reloaded. Memory says "nothing to do", the file on
	// disk still lacks the domain, and the probe dies on a proxy 403.
	if upToDate(desired, path) {
		return false, nil
	}

	if current, err := os.ReadFile(path); err != nil || string(current) != desired {
		if err := os.WriteFile(path, []byte(desired), 0o644); err != nil {
			return false, err
		}
	}

	if err := reload(container); err != nil {
		return false, err // lastReloaded stays put, so the next tick retries
	}
	lastReloaded = desired
	return true, nil
}

// reload asks squid to re-read the allowlist.
//
// The file is bind-mounted, so the host write is already visible inside the
// container — no copy needed, and `docker cp` can't replace a mount point
// anyway ("device or resource busy"). Squid does not watch the file, so it
// still needs an explicit reconfigure to pick the change up.
func reload(container string) error {
	out, err := exec.Command("docker", "exec", container, "squid", "-k", "reconfigure").CombinedOutput()
	if err != nil {
		return fmt.Errorf("squid reconfigure: %w (%s)", err, strings.TrimSpace(string(out)))
	}
	return nil
}
