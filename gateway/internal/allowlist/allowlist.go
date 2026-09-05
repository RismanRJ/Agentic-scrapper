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

// Sync regenerates the allowlist from approved connectors and makes squid
// re-read it. Returns whether anything changed.
func Sync(ctx context.Context, db *pgxpool.Pool, path, container string) (bool, error) {
	domains, err := ApprovedDomains(ctx, db)
	if err != nil {
		return false, err
	}
	desired := Build(domains)

	if desired == lastReloaded {
		return false, nil
	}

	if current, err := os.ReadFile(path); err != nil || string(current) != desired {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			return false, err
		}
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
