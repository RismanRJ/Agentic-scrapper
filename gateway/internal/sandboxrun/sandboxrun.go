// Package sandboxrun launches one ephemeral, resource-capped container per
// scrape job via the Docker socket (design doc §6 bullet 3). This is the
// only thing in the system that touches the Docker socket — the Celery
// worker never does, so a bug in connector parsing or scraper code can't
// escalate into container-launch capability.
//
// Every docker invocation goes through exec.CommandContext with an argv
// slice, never through a shell — so even though job parameters (including
// user-controlled connector content) end up as part of a docker CLI
// argument (an -e VALUE), there is no shell to inject into: the value is
// passed to execve() as one opaque argument, exactly like any other argv
// element.
package sandboxrun

import (
	"bytes"
	"context"
	"fmt"
	"os/exec"
	"regexp"
	"strconv"
	"time"
)

type Config struct {
	Image           string        // e.g. "agentic-scrapper-worker-scrape"
	Network         string        // e.g. "sandbox" — the internal, no-egress-by-default network
	HostSeccompPath string        // path as seen by the DOCKER DAEMON (host path, not this container's)
	MemoryLimit     string        // docker --memory syntax, e.g. "256m"
	CPULimit        string        // docker --cpus syntax, e.g. "0.5"
	PidsLimit       int
	Timeout         time.Duration
	ProxyURL        string // egress-proxy address, e.g. "http://egress-proxy:3128"
	NoProxy         string
}

type Result struct {
	ExitCode  int    `json:"exit_code"`
	OOMKilled bool   `json:"oom_killed"`
	TimedOut  bool   `json:"timed_out"`
	Stdout    string `json:"stdout"`
}

var jobIDPattern = regexp.MustCompile(`^[a-fA-F0-9-]{36}$`)

// Run starts a container named "scrape-<jobID>", waits for it to exit (or
// kills it at the timeout), and returns its exit status plus captured
// stdout. It always attempts container cleanup (docker rm -f) even on
// error paths.
func Run(ctx context.Context, cfg Config, jobID, jobSpecJSON string) (*Result, error) {
	if !jobIDPattern.MatchString(jobID) {
		return nil, fmt.Errorf("job id %q is not a valid uuid", jobID)
	}
	name := "scrape-" + jobID

	runArgs := []string{
		"run", "-d", "--name", name,
		"--network", cfg.Network,
		"--memory", cfg.MemoryLimit,
		"--memory-swap", cfg.MemoryLimit, // disable swap headroom past the memory cap
		"--cpus", cfg.CPULimit,
		"--pids-limit", strconv.Itoa(cfg.PidsLimit),
		"--read-only",
		// Chromium (tier 2's fallback) is launched with
		// --disable-dev-shm-usage, which redirects its shared memory from
		// /dev/shm to /tmp. At 64m the renderer dies mid-page and reports
		// "Page crashed", which reads like a broken site rather than a cap
		// we set. Sized for a browser now that a browser runs here; noexec
		// stays, since nothing should ever be executed out of scratch.
		"--tmpfs", "/tmp:size=512m,noexec",
		"--security-opt", "seccomp=" + cfg.HostSeccompPath,
		"--cap-drop", "ALL",
		"--security-opt", "no-new-privileges",
		"-e", "HTTP_PROXY=" + cfg.ProxyURL,
		"-e", "HTTPS_PROXY=" + cfg.ProxyURL,
		"-e", "NO_PROXY=" + cfg.NoProxy,
		"-e", "JOB_SPEC_JSON=" + jobSpecJSON,
		cfg.Image,
		"python", "sandboxed_scrape_cli.py",
	}

	defer func() {
		// best-effort cleanup; container may not exist if `run` itself failed
		_ = exec.Command("docker", "rm", "-f", name).Run()
	}()

	if out, err := exec.CommandContext(ctx, "docker", runArgs...).CombinedOutput(); err != nil {
		return nil, fmt.Errorf("docker run failed: %w (%s)", err, string(out))
	}

	waitCtx, cancel := context.WithTimeout(ctx, cfg.Timeout)
	defer cancel()

	waitCmd := exec.CommandContext(waitCtx, "docker", "wait", name)
	var waitOut bytes.Buffer
	waitCmd.Stdout = &waitOut
	waitErr := waitCmd.Run()

	if waitCtx.Err() == context.DeadlineExceeded {
		_ = exec.Command("docker", "kill", name).Run()
		logs, _ := exec.Command("docker", "logs", name).CombinedOutput()
		return &Result{TimedOut: true, Stdout: string(logs)}, nil
	}
	if waitErr != nil {
		return nil, fmt.Errorf("docker wait failed: %w", waitErr)
	}

	exitCode, err := strconv.Atoi(string(bytes.TrimSpace(waitOut.Bytes())))
	if err != nil {
		return nil, fmt.Errorf("could not parse docker wait output %q: %w", waitOut.String(), err)
	}

	logs, err := exec.Command("docker", "logs", name).CombinedOutput()
	if err != nil {
		return nil, fmt.Errorf("docker logs failed: %w", err)
	}

	oomKilled, err := inspectOOMKilled(name)
	if err != nil {
		return nil, err
	}

	return &Result{ExitCode: exitCode, OOMKilled: oomKilled, Stdout: string(logs)}, nil
}

func inspectOOMKilled(name string) (bool, error) {
	out, err := exec.Command("docker", "inspect", "--format", "{{.State.OOMKilled}}", name).CombinedOutput()
	if err != nil {
		return false, fmt.Errorf("docker inspect failed: %w (%s)", err, string(out))
	}
	return string(bytes.TrimSpace(out)) == "true", nil
}
