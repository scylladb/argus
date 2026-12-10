package models

import (
	"fmt"
	"strings"

	"github.com/scylladb/argus/cli/internal/output"
)

// TestMoveRequest is the body of POST /api/v1/test/<test>/move and its
// preview. A build id that an existing test holds merges the moved test into
// it; any other build id renames the moved test.
type TestMoveRequest struct {
	BuildID string `json:"buildId"`
}

// TestMoveRef is one side of a move: the moved test or the test it becomes.
// ID is null for the target of a rename.
type TestMoveRef struct {
	ID         *string `json:"id"`
	BuildID    string  `json:"build_id"`
	Name       string  `json:"name"`
	Release    string  `json:"release"`
	Group      string  `json:"group"`
	PluginName *string `json:"plugin_name"`
}

// TestMoveRun is a run that moves with the test.
type TestMoveRun struct {
	ID          string `json:"id"`
	PluginName  string `json:"plugin_name"`
	BuildNumber *int   `json:"build_number"`
	StartTime   string `json:"start_time"`
}

// TestMoveReference counts the rows of one table that a move rewrites.
type TestMoveReference struct {
	Table string   `json:"table"`
	Count int      `json:"count"`
	Names []string `json:"names"`
}

// TestMoveJenkins is what a move does to the Jenkins job: rename, relocate,
// delete, already-moved, skip-missing or none.
type TestMoveJenkins struct {
	Action string  `json:"action"`
	Source *string `json:"source"`
	Target *string `json:"target"`
	Note   *string `json:"note"`
}

// TestMovePreview is the response of POST /api/v1/test/<test>/move/preview.
// A move with blockers is refused.
type TestMovePreview struct {
	Mode                  string              `json:"mode"`
	Source                TestMoveRef         `json:"source"`
	Target                TestMoveRef         `json:"target"`
	Runs                  []TestMoveRun       `json:"runs"`
	References            []TestMoveReference `json:"references"`
	BuildNumberCollisions []int               `json:"build_number_collisions"`
	Jenkins               TestMoveJenkins     `json:"jenkins"`
	Warnings              []string            `json:"warnings"`
	Blockers              []string            `json:"blockers"`
}

// TestMoveResult is the response of POST /api/v1/test/<test>/move.
type TestMoveResult struct {
	Mode      string `json:"mode"`
	TestID    string `json:"test_id"`
	BuildID   string `json:"build_id"`
	RunsMoved int    `json:"runs_moved"`
}

// JenkinsLine describes the Jenkins step of the move in one sentence.
func (p TestMovePreview) JenkinsLine() string {
	j := p.Jenkins
	switch j.Action {
	case "rename":
		return fmt.Sprintf("Renames the job %s to %s, keeping its builds", deref(j.Source), deref(j.Target))
	case "relocate":
		return fmt.Sprintf("Moves the job %s to %s, keeping its builds", deref(j.Source), deref(j.Target))
	case "delete":
		return fmt.Sprintf("Deletes the job %s and its builds", deref(j.Source))
	default:
		return deref(j.Note)
	}
}

// Tables implements output.MultiTabular.
func (p TestMovePreview) Tables() []output.NamedTable {
	collisions := make([]string, 0, len(p.BuildNumberCollisions))
	for _, n := range p.BuildNumberCollisions {
		collisions = append(collisions, fmt.Sprintf("#%d", n))
	}
	summary := rowsTable{headers: []string{"Key", "Value"}, rows: [][]string{
		{"Mode", p.Mode},
		{"From", fmt.Sprintf("%s (%s / %s)", p.Source.BuildID, p.Source.Release, p.Source.Group)},
		{"To", fmt.Sprintf("%s (%s / %s)", p.Target.BuildID, p.Target.Release, p.Target.Group)},
		{"Jenkins", p.JenkinsLine()},
		{"Runs moved", fmt.Sprint(len(p.Runs))},
		{"In both jobs", strings.Join(collisions, ", ")},
	}}
	runs := rowsTable{headers: []string{"Build", "Started", "Plugin", "Run ID"}}
	for _, r := range p.Runs {
		build := ""
		if r.BuildNumber != nil {
			build = fmt.Sprintf("#%d", *r.BuildNumber)
		}
		runs.rows = append(runs.rows, []string{build, r.StartTime, r.PluginName, r.ID})
	}
	refs := rowsTable{headers: []string{"Table", "Rows", "Names"}}
	for _, r := range p.References {
		refs.rows = append(refs.rows, []string{r.Table, fmt.Sprint(r.Count), strings.Join(r.Names, ", ")})
	}
	tables := []output.NamedTable{
		{Name: "Move", Tab: summary},
		{Name: "Runs", Tab: runs},
		{Name: "References", Tab: refs},
	}
	if len(p.Warnings) > 0 {
		tables = append(tables, output.NamedTable{Name: "Warnings", Tab: listTable("Warning", p.Warnings)})
	}
	if len(p.Blockers) > 0 {
		tables = append(tables, output.NamedTable{Name: "Blockers", Tab: listTable("Blocker", p.Blockers)})
	}
	return tables
}

// Headers implements output.Tabular.
func (TestMoveResult) Headers() []string {
	return []string{"Mode", "Test ID", "Build ID", "Runs moved"}
}

// Rows implements output.Tabular.
func (r TestMoveResult) Rows() [][]string {
	return [][]string{{r.Mode, r.TestID, r.BuildID, fmt.Sprint(r.RunsMoved)}}
}

type rowsTable struct {
	headers []string
	rows    [][]string
}

func (t rowsTable) Headers() []string { return t.headers }
func (t rowsTable) Rows() [][]string  { return t.rows }

func listTable(header string, items []string) rowsTable {
	t := rowsTable{headers: []string{header}}
	for _, item := range items {
		t.rows = append(t.rows, []string{item})
	}
	return t
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}
