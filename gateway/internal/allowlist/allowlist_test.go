package allowlist

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func equal(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestCollapseNormalizesToDottedForm(t *testing.T) {
	got := Collapse([]string{"books.toscrape.com", "Example.COM "})
	want := []string{".books.toscrape.com", ".example.com"}
	if !equal(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestCollapseDropsChildrenCoveredByAParent(t *testing.T) {
	// The exact shape that makes squid FATAL at startup:
	// "'.books.toscrape.com' is a subdomain of '.toscrape.com'".
	got := Collapse([]string{"toscrape.com", "books.toscrape.com", "quotes.toscrape.com"})
	want := []string{".toscrape.com"}
	if !equal(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestCollapseKeepsUnrelatedDomains(t *testing.T) {
	got := Collapse([]string{"a.com", "b.com"})
	if !equal(got, []string{".a.com", ".b.com"}) {
		t.Fatalf("unrelated domains must both survive, got %v", got)
	}
}

func TestCollapseDoesNotTreatASuffixMatchAsCoverage(t *testing.T) {
	// "notexample.com" ends with "example.com" as a string but is a
	// different domain — the dotted form is what makes this safe.
	got := Collapse([]string{"example.com", "notexample.com"})
	if len(got) != 2 {
		t.Fatalf("expected both domains kept, got %v", got)
	}
}

func TestCollapseDedupes(t *testing.T) {
	got := Collapse([]string{"a.com", ".a.com", "A.com"})
	if !equal(got, []string{".a.com"}) {
		t.Fatalf("got %v", got)
	}
}

func TestCollapseEmptyYieldsPlaceholder(t *testing.T) {
	// squid refuses to start on an empty dstdomain file.
	got := Collapse(nil)
	if !equal(got, []string{placeholder}) {
		t.Fatalf("expected placeholder for an empty set, got %v", got)
	}
}

func TestBuildMarksTheFileGenerated(t *testing.T) {
	out := Build([]string{"example.com"})
	if !strings.Contains(out, "GENERATED") {
		t.Fatal("generated file must say so — it gets overwritten")
	}
	if !strings.Contains(out, ".example.com\n") {
		t.Fatalf("missing domain entry:\n%s", out)
	}
}

// A relative default path resolved against the wrong working directory used
// to be silently survivable: MkdirAll built a parallel tree, the correct
// content was written into it, squid reconfigured off the real (untouched)
// file and reported success. Probe grants never landed and nothing said so.
func TestSyncRefusesAPathWhoseDirectoryDoesNotExist(t *testing.T) {
	missing := filepath.Join(t.TempDir(), "not-created-by-us", "allowlist.txt")

	// nil db is fine: the directory check must fail before any query runs.
	_, err := Sync(context.Background(), nil, missing, "unused-container")
	if err == nil {
		t.Fatal("expected an error for a missing allowlist directory, got nil")
	}
	if _, statErr := os.Stat(filepath.Dir(missing)); statErr == nil {
		t.Fatal("Sync created the directory; it must not invent a path squid isn't mounting")
	}
}

// Two processes write this file (api on probe/approval, orchestrator on its
// tick). A purely in-memory "I already reloaded this" marker is wrong for
// the second writer: the first can have rewritten the file since. The bug
// this reproduces cost a probe its egress and surfaced as a proxy 403.
func TestSyncRewritesWhenAnotherWriterChangedTheFile(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "allowlist.txt")

	content := Build([]string{"example.com"})
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	lastReloaded = content // as if this process had just reloaded it
	defer func() { lastReloaded = "" }()

	// The other process drops the domain.
	if err := os.WriteFile(path, []byte(Build(nil)), 0o644); err != nil {
		t.Fatal(err)
	}

	// Same desired content as our marker — the old code returned early here
	// and left the file without the domain.
	if upToDate(content, path) {
		t.Fatal("Sync would skip: disk no longer matches, the write must happen")
	}
}

func TestSyncSkipsWhenMemoryAndDiskBothAgree(t *testing.T) {
	path := filepath.Join(t.TempDir(), "allowlist.txt")
	content := Build([]string{"example.com"})
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	lastReloaded = content
	defer func() { lastReloaded = "" }()

	if !upToDate(content, path) {
		t.Fatal("nothing changed; squid should not be reconfigured on every tick")
	}
}

func TestSyncReloadsWhenDiskIsCurrentButSquidWasNever(t *testing.T) {
	// A previous run wrote the file and then failed to reload. Disk looks
	// right, squid is stale, and only the memory half catches it.
	path := filepath.Join(t.TempDir(), "allowlist.txt")
	content := Build([]string{"example.com"})
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	lastReloaded = ""

	if upToDate(content, path) {
		t.Fatal("squid was never reloaded with this content; the reload must happen")
	}
}
