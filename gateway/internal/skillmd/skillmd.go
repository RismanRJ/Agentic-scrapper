// Package skillmd does structural (not semantic) parsing of a connector's
// skill.md at upload time: split frontmatter from body, confirm it's valid
// YAML, and pull out the two fields the API needs to index the row (name,
// domain). It deliberately does NOT re-implement the deep validation that
// lives in worker/connector/{schema,parser}.py — SSRF/allowed_actions/
// max_pages checks. That validation runs for real, in Python, at the Phase 8
// sandboxed dry-run before a connector can ever be approved to run
// unattended. Duplicating it here would mean keeping two implementations of
// the same security rules in sync, which is worse than a single deep check
// enforced right before a connector actually executes.
package skillmd

import (
	"errors"
	"fmt"
	"net/url"
	"strings"

	"github.com/goccy/go-yaml"
)

const delimiter = "---"

type Parsed struct {
	Name         string
	Domain       string
	Frontmatter  map[string]any
	FrontmatterY string
	Body         string
}

func Parse(raw string) (*Parsed, error) {
	fm, body, err := splitFrontmatter(raw)
	if err != nil {
		return nil, err
	}

	var doc map[string]any
	if err := yaml.Unmarshal([]byte(fm), &doc); err != nil {
		return nil, fmt.Errorf("invalid frontmatter YAML: %w", err)
	}

	name, _ := doc["name"].(string)
	if strings.TrimSpace(name) == "" {
		return nil, errors.New("frontmatter must include a non-empty 'name'")
	}

	baseURL, _ := doc["base_url"].(string)
	if strings.TrimSpace(baseURL) == "" {
		return nil, errors.New("frontmatter must include a non-empty 'base_url'")
	}
	parsedURL, err := url.Parse(baseURL)
	if err != nil || parsedURL.Hostname() == "" {
		return nil, fmt.Errorf("base_url is not a valid absolute URL: %q", baseURL)
	}

	return &Parsed{
		Name:         name,
		Domain:       parsedURL.Hostname(),
		Frontmatter:  doc,
		FrontmatterY: fm,
		Body:         body,
	}, nil
}

func splitFrontmatter(raw string) (frontmatter, body string, err error) {
	trimmed := strings.TrimPrefix(raw, "\ufeff") // strip a leading UTF-8 BOM, if present
	trimmed = strings.TrimLeft(trimmed, " \t\r\n")
	if !strings.HasPrefix(trimmed, delimiter) {
		return "", "", errors.New("skill.md must start with a '---' frontmatter block")
	}
	rest := trimmed[len(delimiter):]
	rest = strings.TrimPrefix(rest, "\r\n")
	rest = strings.TrimPrefix(rest, "\n")

	idx := strings.Index(rest, "\n"+delimiter)
	if idx == -1 {
		return "", "", errors.New("skill.md frontmatter block is not closed with '---'")
	}
	frontmatter = rest[:idx]

	afterClose := rest[idx+len("\n"+delimiter):]
	afterClose = strings.TrimPrefix(afterClose, "\r\n")
	afterClose = strings.TrimPrefix(afterClose, "\n")
	body = afterClose

	return frontmatter, body, nil
}
