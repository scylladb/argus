package services

import (
	"context"
	"fmt"

	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/models"
)

// TestMoveService moves a test and its history to another build id. The moved
// test is addressed by its build_system_id; a target build id that another
// test holds merges the two, any other build id renames the test.
type TestMoveService struct {
	client *api.Client
}

// NewTestMoveService constructs a [TestMoveService].
func NewTestMoveService(client *api.Client) *TestMoveService {
	return &TestMoveService{client: client}
}

// Preview reports what moving the test at buildID to targetBuildID changes,
// and what blocks the move, without changing anything.
func (s *TestMoveService) Preview(ctx context.Context, buildID, targetBuildID string) (models.TestMovePreview, error) {
	return postTestMove[models.TestMovePreview](ctx, s.client, fmt.Sprintf(api.TestMovePreview, buildID), targetBuildID)
}

// Move moves the test at buildID to targetBuildID. The server recomputes the
// preview and refuses a move that has blockers.
func (s *TestMoveService) Move(ctx context.Context, buildID, targetBuildID string) (models.TestMoveResult, error) {
	return postTestMove[models.TestMoveResult](ctx, s.client, fmt.Sprintf(api.TestMove, buildID), targetBuildID)
}

func postTestMove[T any](ctx context.Context, client *api.Client, route, targetBuildID string) (T, error) {
	var zero T
	req, err := client.NewRequest(ctx, "POST", route, models.TestMoveRequest{BuildID: targetBuildID})
	if err != nil {
		return zero, err
	}
	return api.DoJSON[T](client, req)
}
