package plans

import (
	"strings"
	"testing"
)

// Schedule granularity is what the tiers sell, so a rejection has to name
// the plan that would allow it — "not permitted" alone is a wall with no
// door, and this is exactly the moment a user decides whether to upgrade.
func TestCheckIntervalNamesThePlanAndTheLimit(t *testing.T) {
	free := Plan{Name: "Free", MinIntervalMinutes: 1440}

	reason := free.CheckInterval(60)
	if reason == "" {
		t.Fatal("hourly must be refused on a daily plan")
	}
	for _, want := range []string{"Free", "1 day", "1 hour"} {
		if !strings.Contains(reason, want) {
			t.Errorf("reason %q should mention %q", reason, want)
		}
	}
}

func TestCheckIntervalAllowsTheExactLimit(t *testing.T) {
	hourly := Plan{Name: "Hourly", MinIntervalMinutes: 60}
	if reason := hourly.CheckInterval(60); reason != "" {
		t.Fatalf("60 minutes is the limit, not past it: %s", reason)
	}
}

func TestCheckIntervalAllowsLessFrequentThanTheLimit(t *testing.T) {
	hourly := Plan{Name: "Hourly", MinIntervalMinutes: 60}
	if reason := hourly.CheckInterval(1440); reason != "" {
		t.Fatalf("running less often is always allowed: %s", reason)
	}
}

func TestManualIsAlwaysAllowed(t *testing.T) {
	// 0 means "only when I press run", which no plan restricts.
	free := Plan{Name: "Free", MinIntervalMinutes: 1440}
	if reason := free.CheckInterval(0); reason != "" {
		t.Fatalf("manual must never be gated: %s", reason)
	}
}

func TestHumanIntervalReadsLikeThePricingPage(t *testing.T) {
	cases := map[int]string{
		0:    "manually",
		15:   "15 minutes",
		60:   "1 hour",
		720:  "12 hours",
		1440: "1 day",
		2880: "2 days",
		90:   "90 minutes",
	}
	for minutes, want := range cases {
		if got := HumanInterval(minutes); got != want {
			t.Errorf("HumanInterval(%d) = %q, want %q", minutes, got, want)
		}
	}
}

// Retention is sold the same way cadence is, so it refuses the same way:
// by naming the tier that would allow it.
func TestCheckRetentionNamesThePlan(t *testing.T) {
	free := Plan{Name: "Free", MaxRetentionDays: 3}

	reason := free.CheckRetention(7)
	if reason == "" {
		t.Fatal("7 days must be refused on a 3-day plan")
	}
	if !strings.Contains(reason, "Free") || !strings.Contains(reason, "3") {
		t.Errorf("reason %q should name the plan and its limit", reason)
	}
}

func TestCheckRetentionAllowsTheExactLimit(t *testing.T) {
	free := Plan{Name: "Free", MaxRetentionDays: 3}
	if reason := free.CheckRetention(3); reason != "" {
		t.Fatalf("3 days is the limit, not past it: %s", reason)
	}
}

func TestCheckRetentionAllowsShorterThanTheLimit(t *testing.T) {
	// Keeping data for less time is always fine — it is the direction that
	// costs nothing and reduces exposure.
	hourly := Plan{Name: "Hourly", MaxRetentionDays: 7}
	if reason := hourly.CheckRetention(1); reason != "" {
		t.Fatalf("shorter retention must always be allowed: %s", reason)
	}
}

func TestCheckRetentionRejectsZero(t *testing.T) {
	free := Plan{Name: "Free", MaxRetentionDays: 3}
	if free.CheckRetention(0) == "" {
		t.Fatal("zero-day retention would delete items as they are written")
	}
}
