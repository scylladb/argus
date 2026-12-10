package cmd

import (
	"errors"
	"fmt"
	"strings"

	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/models"
	"github.com/spf13/cobra"
)

// addRunRefFlags registers --run-id, and --build-id with --build-number as the
// other way to name a run. With required, one of the two must be given.
func addRunRefFlags(c *cobra.Command, required bool) {
	c.Flags().String("run-id", "", "Run UUID")
	c.Flags().String("build-id", "", "Jenkins job path of the build, e.g. scylla-master/longevity/longevity-100gb-4h")
	c.Flags().Int("build-number", 0, "Jenkins build number, used with --build-id")
	c.MarkFlagsMutuallyExclusive("run-id", "build-id")
	c.MarkFlagsRequiredTogether("build-id", "build-number")
	if required {
		c.MarkFlagsOneRequired("run-id", "build-id")
	}
}

// runRefGiven reports whether the flags name a run.
func runRefGiven(c *cobra.Command) bool {
	return c.Flags().Changed("run-id") || c.Flags().Changed("build-id")
}

// resolveRunRef returns the run that the flags of addRunRefFlags name. A build
// must have exactly one run.
func resolveRunRef(c *cobra.Command) (string, error) {
	runID, _ := c.Flags().GetString("run-id")
	buildID, _ := c.Flags().GetString("build-id")
	if buildID == "" {
		return runID, nil
	}
	buildNumber, _ := c.Flags().GetInt("build-number")

	ctx := c.Context()
	client := APIClientFrom(ctx)
	req, err := client.NewRequest(ctx, "GET", fmt.Sprintf(api.TestRunsByBuild, buildID, buildNumber), nil)
	if err != nil {
		return "", err
	}
	build, err := api.DoJSON[models.RunsByBuild](client, req)
	if err != nil {
		return "", fmt.Errorf("resolving build %s #%d: %w", buildID, buildNumber, err)
	}
	switch len(build.Runs) {
	case 0:
		return "", fmt.Errorf("build %s #%d has no runs", buildID, buildNumber)
	case 1:
		return build.Runs[0].RunID, nil
	}
	var b strings.Builder
	fmt.Fprintf(&b, "build %s #%d has %d runs, pick one with --run-id:", buildID, buildNumber, len(build.Runs))
	for _, run := range build.Runs {
		fmt.Fprintf(&b, "\n  %s (%s)", run.RunID, run.PluginName)
	}
	return "", errors.New(b.String())
}
