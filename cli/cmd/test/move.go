package test

import (
	"bufio"
	"fmt"
	"os"
	"strings"

	"github.com/scylladb/argus/cli/internal/cmdctx"
	"github.com/scylladb/argus/cli/internal/logging"
	"github.com/scylladb/argus/cli/internal/services"
	"github.com/spf13/cobra"
)

// registerMove adds the "move" sub-command to parent.
func registerMove(parent *cobra.Command) {
	cmd := &cobra.Command{
		Use:   "move",
		Short: "Move a test and its history to another build id",
		Long: `Move a test, its runs and every reference to it to another build id.

When --to names the build id of an existing test, the test is merged into it:
its runs, comments, issue links, results, views and plans move to that test,
the moved test is deleted, and so is its Jenkins job with its builds. Any other
build id renames the test in place: it keeps its id, release and group, its
runs move under the new build id, and its Jenkins job is renamed or moved to
the new path, keeping its builds.

Both releases must be marked user editable. The command prints what the move
changes, then asks for confirmation unless --yes is given. Use --dry-run to
print it and stop.

  argus test move --build-id scylla-2026.2/longevity/longevity-100gb-4h \
    --to scylla-2026.2/longevity/longevity-100gb-4h-tablets --dry-run
  argus test move --release scylla-2026.2 --test longevity/longevity-100gb-4h \
    --to scylla-2026.2/longevity/longevity-100gb-8h --yes`,
		RunE: runMove,
	}

	addAddressingFlags(cmd)
	cmd.Flags().String("to", "", "Build id to move the test to (required)")
	cmd.Flags().Bool("dry-run", false, "Print what the move changes and exit without moving")
	cmd.Flags().Bool("yes", false, "Skip the confirmation prompt")
	_ = cmd.MarkFlagRequired("to")
	cmd.MarkFlagsMutuallyExclusive("dry-run", "yes")

	parent.AddCommand(cmd)
}

// runMove is the RunE handler for "test move".
func runMove(cmd *cobra.Command, _ []string) error {
	cmd.SilenceUsage = true
	ctx := cmd.Context()
	client := cmdctx.APIClientFrom(ctx)
	out := cmdctx.OutputterFrom(ctx)
	c := cmdctx.CacheFrom(ctx)
	log := logging.For(cmdctx.LoggerFrom(ctx), "test-move")

	buildID, err := resolveBuildID(ctx, cmd, client, c)
	if err != nil {
		return err
	}
	target, _ := cmd.Flags().GetString("to")
	target = strings.TrimSpace(target)
	dryRun, _ := cmd.Flags().GetBool("dry-run")
	yes, _ := cmd.Flags().GetBool("yes")

	svc := services.NewTestMoveService(client)
	preview, err := svc.Preview(ctx, buildID, target)
	if err != nil {
		log.Error().Err(err).Str("build_id", buildID).Str("to", target).Msg("failed to preview the move")
		return err
	}
	if err := out.Write(preview); err != nil {
		return err
	}
	if len(preview.Blockers) > 0 {
		return fmt.Errorf("cannot move %s: %s", buildID, strings.Join(preview.Blockers, "; "))
	}
	if dryRun {
		log.Info().Str("build_id", buildID).Str("to", target).Msg("dry run: not moving")
		return nil
	}

	if !yes {
		prompt := fmt.Sprintf("Rename %s to %s?", buildID, target)
		if preview.Mode == "merge" {
			prompt = fmt.Sprintf("Merge %s into %s and delete it?", buildID, target)
		}
		ok, err := confirm(prompt)
		if err != nil {
			return err
		}
		if !ok {
			log.Info().Str("build_id", buildID).Msg("move aborted by user")
			return out.Write(map[string]string{"status": "aborted", "build_id": buildID})
		}
	}

	result, err := svc.Move(ctx, buildID, target)
	if err != nil {
		log.Error().Err(err).Str("build_id", buildID).Str("to", target).Msg("failed to move the test")
		return err
	}
	log.Info().Str("build_id", buildID).Str("to", result.BuildID).Int("runs_moved", result.RunsMoved).
		Msg("test moved")
	return out.Write(result)
}

// confirm prints prompt to stderr and reads a y/N answer from stdin.
func confirm(prompt string) (bool, error) {
	fmt.Fprintf(os.Stderr, "%s [y/N]: ", prompt)
	scanner := bufio.NewScanner(os.Stdin)
	if !scanner.Scan() {
		if err := scanner.Err(); err != nil {
			return false, fmt.Errorf("reading confirmation: %w", err)
		}
		return false, nil
	}
	answer := strings.ToLower(strings.TrimSpace(scanner.Text()))
	return answer == "y" || answer == "yes", nil
}
