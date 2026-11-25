import asyncio
from collections import defaultdict
import logging
from uuid import UUID
import json
import re
from argus.backend.plugins.sct.testrun import SCTNemesis, SCTPackage, SCTTestRun
from argus.backend.models.github_issue import GithubIssue, IssueLink
from argus.backend.models.jira import JiraIssue
from argus.backend.util.common import chunk, gather_limited
from argus.backend.util.nemesis_map import get_nemesis_name

LOGGER = logging.getLogger(__name__)


class GraphedStatsService:
    async def get_graphed_stats(self, test_id: UUID, filters=None):
        rows = await SCTTestRun.find(test_id=test_id).only(
            "build_id",
            "build_number",
            "start_time",
            "end_time",
            "id",
            "investigation_status",
            "status",
        ).all()

        run_ids = {r.id for r in rows}
        nemesis_chunks, packages = await asyncio.gather(
            asyncio.gather(*(SCTNemesis.find(run_id__in=batch).all() for batch in chunk(run_ids))),
            SCTPackage.for_runs(run_ids),
        )
        nemesis_rows = [row for rows_chunk in nemesis_chunks for row in rows_chunk]

        nemesis_data = defaultdict(list)
        for row in nemesis_rows:
            nemesis_data[row.run_id].append(row)

        release_data = {
            "test_runs": [],
            "nemesis_data": []
        }

        filter_patterns = []
        if filters:
            try:
                filter_patterns = [re.compile(pattern) for pattern in json.loads(filters)]
            except (json.JSONDecodeError, re.error) as e:
                LOGGER.error(f"Error parsing filters: {e}")

        for run in [row for row in rows if row.investigation_status.lower() != "ignored"]:
            # Skip if build_id matches any filter pattern
            if filter_patterns and any(pattern.search(run.build_id) for pattern in filter_patterns):
                continue
            try:
                version = [package.version for package in packages.get(run.id, []) if package.name == "scylla-server"][0]
            except (IndexError, TypeError):
                version = "unknown"

            duration = (run.end_time - run.start_time).total_seconds() if run.end_time else 0
            release_data["test_runs"].append({
                "build_id": run.build_id,
                "build_number": run.build_number,
                "start_time": run.start_time.timestamp(),
                "duration": duration if duration > 0 else 0,
                "status": run.status,
                "version": version,
                "run_id": str(run.id),
                "investigation_status": run.investigation_status
            })

            if nemeses := nemesis_data.get(run.id):
                for nemesis in [n for n in nemeses if n.status in ("succeeded", "failed")]:
                    release_data["nemesis_data"].append({
                        "version": version,
                        "name": get_nemesis_name(nemesis.name),
                        "start_time": nemesis.start_time,
                        "duration": nemesis.end_time - nemesis.start_time,
                        "status": nemesis.status,
                        "run_id": str(run.id),
                        "stack_trace": nemesis.stack_trace,
                        "build_id": run.build_id,
                        "build_number": run.build_number,
                    })

        return release_data

    async def get_runs_details(self, run_ids: list[UUID]):
        """Get detailed information for provided test runs including assignee and attached issues.

        Args:
            run_ids: List of run IDs to fetch detailed information for

        Returns:
            Dictionary mapping run IDs to their detailed information (build_id, start_time, assignee, version, and issues)
        """
        result = {}

        if not run_ids:
            return result

        async def fetch_test_run(run_id: UUID):
            try:
                return await SCTTestRun.find(id=run_id).only(
                    "id", "status", "build_id", "start_time", "assignee", "investigation_status", "build_number",
                    "build_job_url").first()
            except Exception as e:
                LOGGER.error(f"Failed to fetch test run {run_id}: {str(e)}")
                return None

        link_chunks, fetched_runs, packages = await asyncio.gather(
            asyncio.gather(*(IssueLink.find(run_id__in=batch).only("run_id", "issue_id").all()
                             for batch in chunk(run_ids))),
            gather_limited(fetch_test_run(run_id) for run_id in run_ids),
            SCTPackage.for_runs(run_ids),
        )
        test_runs = dict(zip(run_ids, fetched_runs))

        all_issue_links = {}
        for link in (link for batch_links in link_chunks for link in batch_links):
            all_issue_links.setdefault(str(link.run_id), []).append(link.issue_id)

        all_issue_ids = set()
        for links in all_issue_links.values():
            all_issue_ids.update(links)

        issues_by_id = {}
        if all_issue_ids:
            issue_chunks = list(chunk(list(all_issue_ids)))
            github_chunks, jira_chunks = await asyncio.gather(
                asyncio.gather(*(GithubIssue.find(id__in=batch).only("id", "state", "title", "number", "url").all()
                                 for batch in issue_chunks)),
                asyncio.gather(*(JiraIssue.find(id__in=batch).only("id", "state", "summary", "key", "permalink").all()
                                 for batch in issue_chunks)),
            )
            for issue in (issue for batch in jira_chunks for issue in batch):
                issues_by_id[issue.id] = issue
            for issue in (issue for batch in github_chunks for issue in batch):
                issues_by_id[issue.id] = issue

        # Build result with run and issue details
        for run_id in run_ids:
            try:
                test_run = test_runs.get(run_id)
                if not test_run:
                    result[str(run_id)] = {
                        "build_id": None,
                        "start_time": None,
                        "assignee": None,
                        "version": "unknown",
                        "issues": []
                    }
                    continue

                links = all_issue_links.get(str(run_id), [])
                issues = [issues_by_id[issue_id] for issue_id in links if issue_id in issues_by_id]

                build_number = test_run.build_number

                # Get Scylla version from packages
                for pkg_name in ["scylla-server-upgraded", "scylla-server-upgrade-target", "scylla-server", "scylla-server-target"]:
                    sut_version = next(
                        (f"{pkg.version}-{pkg.date}" for pkg in packages.get(run_id, []) if pkg.name == pkg_name), None)
                    if sut_version:
                        break
                else:
                    sut_version = "unknown"

                result[str(run_id)] = {
                    "build_id": f"{test_run.build_id}#{build_number}",
                    "status": test_run.status,
                    "start_time": test_run.start_time.isoformat(),
                    "assignee": test_run.assignee,
                    "version": sut_version,
                    "investigation_status": test_run.investigation_status,
                    "issues": [
                        {
                            "subtype": "github",
                            "number": issue.number,
                            "state": issue.state,
                            "title": issue.title,
                            "url": issue.url,
                        } if isinstance(issue, GithubIssue) else {
                            "subtype": "jira",
                            "key": issue.key,
                            "state": issue.state,
                            "summary": issue.summary,
                            "permalink": issue.permalink,
                        }
                        for issue in issues
                    ],
                }
            except Exception as e:
                LOGGER.error(f"Error fetching details for run {run_id}: {str(e)}")
                result[str(run_id)] = {
                    "build_id": None,
                    "start_time": None,
                    "assignee": None,
                    "version": "unknown",
                    "issues": []
                }

        return result
