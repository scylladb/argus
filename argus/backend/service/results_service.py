import asyncio
import copy
import logging
import math
import operator
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import List, Dict, Any
from uuid import UUID, uuid4

from dataclasses import dataclass, field
from coodie.aio import execute_raw
from coodie.exceptions import DocumentNotFound

from argus.backend.models.result import ArgusGenericResultMetadata, ArgusGenericResultData, ArgusBestResultData, ColumnMetadata, ArgusGraphView
from argus.backend.error_handlers import DataValidationError
from argus.backend.models.web import ArgusRelease, ArgusTest
from argus.backend.util.common import chunk, gather_limited, select_rows
from argus.backend.plugins.sct.testrun import SCTPackage, SCTTestRun
from argus.backend.service.testrun import TestRunService

LOGGER = logging.getLogger(__name__)

type RunId = str
type ReleasesMap = dict[str, list[RunId]]

RELEASE_RESULTS_WINDOW = timedelta(days=30)
DEFAULT_RUN_LIMIT = 100
MAX_RUN_LIMIT = 1000
DEFAULT_TABLE_LIMIT = 500
MAX_TABLE_LIMIT = 2000
CELL_KEYS_PER_QUERY = 90


@dataclass
class BestResult:
    key: str
    value: float
    result_date: datetime
    run_id: UUID


@dataclass
class Cell:
    column: str
    row: str
    status: str
    value: Any | None = None
    value_text: str | None = None

    def update_cell_status_based_on_rules(self, table_metadata: ArgusGenericResultMetadata, best_results: dict[str, List[BestResult]],
                                          ) -> None:
        column_validation_rules = table_metadata.validation_rules.get(self.column)
        rules = column_validation_rules[-1] if column_validation_rules else {}
        higher_is_better = next(
            (col.higher_is_better for col in table_metadata.columns_meta if col.name == self.column), None)
        if not rules or self.status != "UNSET" or higher_is_better is None:
            return
        is_better = partial(operator.gt, self.value) if higher_is_better else partial(operator.lt, self.value)
        key = f"{self.column}:{self.row}"
        limits = []
        if rules.fixed_limit is not None:
            limits.append(rules.fixed_limit)

        if best_result := best_results.get(key):
            best_value = best_result[-1].value
            if (best_pct := rules.best_pct) is not None:
                multiplier = 1 - best_pct / 100 if higher_is_better else 1 + best_pct / 100
                limits.append(best_value * multiplier)
            if (best_abs := rules.best_abs) is not None:
                limits.append(best_value - best_abs if higher_is_better else best_value + best_abs)
        if all(is_better(limit) for limit in limits):
            self.status = "PASS"
        else:
            self.status = "ERROR"


@dataclass
class RunsDetails:
    ignored: list[RunId]
    packages: dict[RunId, list[SCTPackage]]
    build_id: str = ""
    build_numbers: dict[RunId, int | None] = field(default_factory=dict)


default_options = {
    "scales": {
        "y": {
            "beginAtZero": True,
            "title": {
                "display": True,
                "text": ''
            }
        },
        "x": {
            "type": "time",
            "time": {
                "unit": "day",
                "displayFormats": {
                    "day": "yyyy-MM-dd",
                },
            },
            "title": {
                "display": True,
                "text": 'SUT Date'
            }
        },
    },
    "elements": {
        "line": {
            "tension": .1,
        }
    },
    "plugins": {
        "legend": {
            "position": 'top',
        },
        "title": {
            "display": True,
            "text": ''
        }
    }
}

colors = [
    'rgba(220, 53, 69, 1.0)',  # Soft Red
    'rgba(40, 167, 69, 1.0)',  # Soft Green
    'rgba(0, 123, 255, 1.0)',  # Soft Blue
    'rgba(23, 162, 184, 1.0)',  # Soft Cyan
    'rgba(255, 193, 7, 1.0)',  # Soft Yellow
    'rgba(255, 133, 27, 1.0)',  # Soft Orange
    'rgba(102, 16, 242, 1.0)',  # Soft Purple
    'rgba(111, 207, 151, 1.0)',  # Soft Lime
    'rgba(255, 182, 193, 1.0)',  # Soft Pink
    'rgba(32, 201, 151, 1.0)',  # Soft Teal
    'rgba(134, 83, 78, 1.0)',  # Soft Brown
    'rgba(0, 84, 153, 1.0)',  # Soft Navy
    'rgba(128, 128, 0, 1.0)',  # Soft Olive
    'rgba(255, 159, 80, 1.0)'  # Soft Coral
]
shapes = ["circle", "triangle", "rect", "star", "dash", "crossRot", "line"]
dash_patterns = [
    [0, 0],      # Solid line
    [10, 5],     # Long dash
    [5, 10],     # Long gap
    [15, 5, 5, 5],  # Alternating long and short dashes
    [5, 5, 1, 5],   # Mixed small dash and gap
    [10, 10, 5, 5],  # Alternating medium and small dashes
    [20, 5],        # Very long dash
    [10, 5, 2, 5],   # Long, medium, and small dashes
    [5, 5],  # Standard dashed
]


def get_sorted_data_for_column_and_row(data: List[ArgusGenericResultData], column: str, row: str,
                                       runs_details: RunsDetails, main_package: str) -> List[Dict[str, Any]]:
    points = sorted([{"x": entry.sut_timestamp.strftime('%Y-%m-%dT%H:%M:%SZ'),
                      "y": entry.value,
                      "id": entry.run_id,
                      "build_number": runs_details.build_numbers.get(entry.run_id),
                      }
                     for entry in data if entry.column == column and entry.row == row],
                    key=lambda point: point["x"])
    if not points:
        return points
    packages = runs_details.packages
    prev_versions = {pkg.name: pkg.version + (f" ({pkg.date})" if pkg.date else "")
                     for pkg in packages.get(points[0]["id"], [])}
    points[0]['changes'] = [f"{main_package}: {prev_versions.pop(main_package, None)}"]
    points[0]['dep_change'] = False
    for point in points[1:]:
        changes = []
        mark_dependency_change = False
        current_versions = {pkg.name: pkg.version + (f" ({pkg.date})" if pkg.date else "")
                            for pkg in packages.get(point["id"], [])}
        main_package_version = current_versions.pop(main_package, None)
        for pkg_name in current_versions.keys() | prev_versions.keys():
            curr_ver = current_versions.get(pkg_name)
            prev_ver = prev_versions.get(pkg_name)
            if curr_ver != prev_ver:
                changes.append({'name': pkg_name, 'prev_version': prev_ver, 'curr_version': curr_ver})
                if pkg_name != main_package:
                    mark_dependency_change = True
        point['changes'] = [f"{main_package}: {main_package_version}"] + [
            f"{change['name']}: {change['prev_version']} -> {change['curr_version']}" for change in changes]
        point['dep_change'] = mark_dependency_change
        prev_versions = current_versions
    return points


def get_min_max_y(datasets: List[Dict[str, Any]]) -> (float, float):
    """0.5 - 1.5 of min/max of 50% results"""
    y = [entry['y'] for dataset in datasets for entry in dataset['data'] if entry['y'] is not None]
    if not y:
        return 0, 0
    sorted_y = sorted(y)
    lower_percentile_index = int(0.25 * len(sorted_y))
    upper_percentile_index = int(0.75 * len(sorted_y)) - 1
    y_min = sorted_y[lower_percentile_index]
    y_max = sorted_y[upper_percentile_index]
    return math.floor(0.5 * y_min), math.ceil(1.5 * y_max)


def coerce_values_to_axis_boundaries(datasets: List[Dict[str, Any]], min_y: float, max_y: float) -> List[Dict[str, Any]]:
    """Round values to min/max and provide original value for tooltip"""
    for dataset in datasets:
        for entry in dataset['data']:
            val = entry['y']
            if val is not None:
                if val > max_y:
                    entry['y'] = max_y
                    entry['ori'] = val
                elif val < min_y:
                    entry['y'] = min_y
                    entry['ori'] = val
    return datasets


def calculate_limits(points: List[dict], best_results: List, validation_rules_list: List, higher_is_better: bool) -> List[dict]:
    """Calculate limits for points based on best results and validation rules"""
    for point in points:
        point_date = datetime.strptime(point["x"], '%Y-%m-%dT%H:%M:%SZ')
        validation_rule = next(
            (rule for rule in reversed(validation_rules_list) if rule.valid_from <= point_date),
            validation_rules_list[0]
        )
        best_result = next(
            (result for result in reversed(best_results) if result.result_date <= point_date),
            best_results[0]
        )
        limit_values = []
        if validation_rule.fixed_limit is not None:
            limit_values.append(validation_rule.fixed_limit)
        best_value = best_result.value
        if validation_rule.best_pct is not None:
            multiplier = 1 - validation_rule.best_pct / 100 if higher_is_better else 1 + validation_rule.best_pct / 100
            limit_values.append(best_value * multiplier)
        if validation_rule.best_abs is not None:
            limit_values.append(
                best_value - validation_rule.best_abs if higher_is_better else best_value + validation_rule.best_abs)
        if limit_values:
            limit_value = max(limit_values) if higher_is_better else min(limit_values)
            point['limit'] = limit_value

    return points


def create_datasets_for_column(table: ArgusGenericResultMetadata, data: list[ArgusGenericResultData],
                               best_results: dict[str, List[BestResult]], releases_map: ReleasesMap, column: ColumnMetadata,
                               runs_details: RunsDetails, main_package: str) -> List[Dict]:
    """
    Create datasets (series) for a specific column, splitting by version and showing limit lines.
    """
    datasets = []
    is_fixed_limit_drawn = False

    for idx, row in enumerate(table.rows_meta):
        line_color = colors[idx % len(colors)]
        line_dash = dash_patterns[idx % len(dash_patterns)]
        points = get_sorted_data_for_column_and_row(data, column.name, row, runs_details, main_package)

        datasets.extend(create_release_datasets(points, row, releases_map, line_dash))

        limit_dataset = create_limit_dataset(points, column, row, best_results, table, line_color, is_fixed_limit_drawn)
        if limit_dataset:
            datasets.append(limit_dataset)
            is_fixed_limit_drawn = True

    return datasets


def create_release_datasets(points: list[Dict], row: str, releases_map: ReleasesMap, line_dash: list[int]) -> List[Dict]:
    """
    Create datasets separately for each release.
    """
    release_datasets = []

    for v_idx, (release, run_ids) in enumerate(releases_map.items()):
        release_points = [point for point in points if point["id"] in run_ids]

        if release_points:
            release_datasets.append({
                "label": f"{release} - {row}",
                "borderColor": colors[v_idx % len(colors)],
                "borderWidth": 2,
                "pointRadius": 3,
                "showLine": True,
                "data": release_points,
                "borderDash": line_dash
            })

    return release_datasets


def create_limit_dataset(points: list[Dict], column: ColumnMetadata, row: str, best_results: dict[str, List[BestResult]],
                         table: ArgusGenericResultMetadata, line_color: str, is_fixed_limit_drawn: bool) -> Dict | None:
    """
    Create a dataset for limit lines if applicable.
    """
    key = f"{column.name}:{row}"
    higher_is_better = column.higher_is_better

    if higher_is_better is None:
        return None

    best_result_list = best_results.get(key, [])
    validation_rules_list = table.validation_rules.get(column.name, [])

    if validation_rules_list and best_result_list:
        points = calculate_limits(points, best_result_list, validation_rules_list, higher_is_better)
        limit_points = [{"x": point["x"], "y": point["limit"]} for point in points if 'limit' in point]

        if limit_points and not is_fixed_limit_drawn:
            return {
                "label": "error threshold",
                "borderColor": line_color,
                "borderWidth": 2,
                "borderDash": [5, 5],
                "fill": False,
                "data": limit_points,
                "showLine": True,
                "pointRadius": 0,
                "pointHitRadius": 0,
            }

    return None


def create_chart_options(table: ArgusGenericResultMetadata, column: ColumnMetadata, min_y: float, max_y: float) -> Dict:
    """
    Create options for Chart.js, including title and y-axis configuration.
    """
    options = copy.deepcopy(default_options)
    options["plugins"]["title"]["text"] = f"{table.name} - {column.name}"
    options["plugins"]["subtitle"] = {"text": table.description, "display": True} if table.description else {"text": ""}
    options["scales"]["y"]["title"]["text"] = f"[{column.unit}]" if column.unit else ""
    options["scales"]["y"]["min"] = min_y
    options["scales"]["y"]["max"] = max_y
    return options


def calculate_graph_ticks(graphs: List[Dict]) -> dict[str, str]:
    min_x, max_x = None, None

    for graph in graphs:
        for dataset in graph["data"]["datasets"]:
            if not dataset["data"]:
                continue
            first_x = dataset["data"][0]["x"]
            last_x = dataset["data"][-1]["x"]
            if min_x is None or first_x < min_x:
                min_x = first_x
            if max_x is None or last_x > max_x:
                max_x = last_x
    if not max_x or not min_x:
        return {}  # no data
    return {"min": min_x[:10], "max": max_x[:10]}


def _identify_most_changed_package(packages_list: list[SCTPackage]) -> str:
    version_date_changes: dict[str, set[tuple[str, str]]] = defaultdict(set)

    # avoid counting unrelevant packages when detecting automatically
    packages_list = [pkg for pkg in packages_list if pkg.name in (
        'scylla-server-upgraded', 'scylla-server', 'scylla-manager-server')]
    for package_version in packages_list:
        version_date_changes[package_version.name].add((package_version.version, package_version.date))

    return max(version_date_changes, key=lambda k: len(version_date_changes[k]))


def _split_results_by_release(packages: dict[str, list[SCTPackage]], main_package: str) -> ReleasesMap:
    releases_map = defaultdict(list)
    for run_id, package_versions in packages.items():
        for package in package_versions:
            if package.name == main_package:
                if "dev" in package.version:
                    major_version = 'dev'
                else:
                    major_version = '.'.join(package.version.split('.')[:2])
                releases_map[major_version].append(run_id)
    return releases_map


def create_chartjs(table: ArgusGenericResultMetadata, data: list[ArgusGenericResultData], best_results: dict[str, List[BestResult]],
                   releases_map: ReleasesMap, runs_details: RunsDetails, main_package: str) -> List[Dict]:
    """
    Create Chart.js-compatible graph for each column in the table.
    """
    graphs = []
    columns = [column for column in table.columns_meta
               if column.type != "TEXT" and column.visible is not False]

    for column in columns:
        datasets = create_datasets_for_column(table, data, best_results, releases_map,
                                              column, runs_details, main_package)

        if datasets:
            min_y, max_y = get_min_max_y(datasets)
            datasets = coerce_values_to_axis_boundaries(datasets, min_y, max_y)
            options = create_chart_options(table, column, min_y, max_y)
            graphs.append({"options": options, "data": {"datasets": datasets}, "build_id": runs_details.build_id})

    return graphs


class ResultsService:

    def __init__(self):
        self._runs_details: dict[UUID, asyncio.Future[RunsDetails]] = {}

    def _remove_duplicate_packages(self, packages: List[SCTPackage]) -> List[SCTPackage]:
        """removes scylla packages that are considered as duplicates:
        scylla-server-upgraded, scylla-server-upgrade-target, sylla-server, scylla-server-target
        (first found is kept)"""
        packages_to_remove = ["scylla-server-upgraded",
                              "scylla-server-upgrade-target",  "scylla-server", "scylla-server-target"]
        for package in packages_to_remove[:]:
            if any(package == p.name for p in packages):
                packages_to_remove.remove(package)
                break
        packages = [p for p in packages if p.name not in packages_to_remove]
        return packages

    async def _get_runs_details(self, test_id: UUID) -> RunsDetails:
        if (pending := self._runs_details.get(test_id)) is None:
            pending = self._runs_details[test_id] = asyncio.ensure_future(self._load_runs_details(test_id))
        return await pending

    async def _load_runs_details(self, test_id: UUID) -> RunsDetails:
        test = (await select_rows(ArgusTest.find(id=test_id), "plugin_name", "build_system_id"))[0]
        plugin = TestRunService().get_plugin(test["plugin_name"])
        rows = await select_rows(plugin.model.find(test_id=test_id), "id", "investigation_status", "build_number")
        ignored_runs = [row["id"] for row in rows if row["investigation_status"].lower() == "ignored"]
        packages = {}
        if plugin.model is SCTTestRun:
            stored = await SCTPackage.for_runs(row["id"] for row in rows if row["id"] not in ignored_runs)
            packages = {run_id: self._remove_duplicate_packages(run_packages) for run_id, run_packages in stored.items()}
        return RunsDetails(ignored=ignored_runs, packages=packages, build_id=test["build_system_id"],
                           build_numbers={row["id"]: row["build_number"] for row in rows})

    async def _get_tables_metadata(self, test_id: UUID) -> list[ArgusGenericResultMetadata]:
        tables_meta = await select_rows(ArgusGenericResultMetadata.find(test_id=test_id), "name", "description",
                                        "columns_meta", "rows_meta", "validation_rules", "sut_package_name")
        return [ArgusGenericResultMetadata(test_id=test_id, **table) for table in tables_meta]

    async def _get_tables_data(self, test_id: UUID, table_name: str, ignored_runs: list[RunId],
                               start_date: datetime | None = None,
                               end_date: datetime | None = None) -> list[ArgusGenericResultData]:
        query = ArgusGenericResultData.find(test_id=test_id, name=table_name)
        if start_date:
            query = query.filter(sut_timestamp__gte=start_date)
        if end_date:
            query = query.filter(sut_timestamp__lte=end_date)
        if start_date or end_date:
            query = query.allow_filtering()
        data = await select_rows(query, "run_id", "column", "row", "value", "status", "sut_timestamp")
        return [ArgusGenericResultData(test_id=test_id, name=table_name, **cell)
                for cell in data if cell["run_id"] not in ignored_runs]

    async def get_table_metadata(self, test_id: UUID, table_name: str) -> ArgusGenericResultMetadata:
        table_meta = await select_rows(ArgusGenericResultMetadata.find(test_id=test_id, name=table_name),
                                       *ArgusGenericResultMetadata.model_fields)
        return ArgusGenericResultMetadata(**table_meta[0]) if table_meta else None

    async def get_run_results(self, test_id: UUID, run_id: UUID, key_metrics: list[str] | None = None,
                              include_hidden: bool = False) -> list:
        query_fields = ["column", "row", "value", "value_text", "status"]
        raw_query = (f"SELECT {','.join(query_fields)}, WRITETIME(status) as ordering "
                     f"FROM {ArgusGenericResultData._get_keyspace()}.{ArgusGenericResultData.table_name()} "
                     "WHERE test_id = ? AND run_id = ? AND name = ?")
        tables_meta = await self._get_tables_metadata(test_id=test_id)
        tables_cells = await asyncio.gather(*(execute_raw(raw_query, [test_id, run_id, table.name])
                                              for table in tables_meta))
        table_entries = []
        for table, cells in zip(tables_meta, tables_cells):
            if key_metrics:
                cells = [cell for cell in cells if cell['column'] in key_metrics]
            if not cells:
                continue

            table_name = table.name
            table_description = table.description
            column_types_map = {col_meta.name: col_meta.type for col_meta in table.columns_meta}
            column_names = [col_meta.name for col_meta in table.columns_meta
                            if include_hidden or col_meta.visible is not False]

            table_data = {
                'description': table_description,
                'table_data': {},
                'columns': [],
                'rows': [],
                'table_status': 'PASS',
            }

            present_columns = {cell['column'] for cell in cells}
            present_rows = {cell['row'] for cell in cells}

            # Filter columns based on presence in cells and visibility
            table_data['columns'] = [
                col_meta for col_meta in table.columns_meta
                if col_meta.name in present_columns and col_meta.name in column_names
            ]
            table_data['rows'] = [
                row for row in table.rows_meta if row in present_rows
            ]

            for row in table_data['rows']:
                table_data['table_data'][row] = {}

            for cell in cells:
                column = cell['column']
                row = cell['row']
                value = cell.get('value') if cell.get('value') is not None else cell.get('value_text')
                status = cell['status']

                if column in column_names and row in table_data['rows']:
                    table_data['table_data'][row][column] = {
                        'value': value,
                        'status': status,
                        'type': column_types_map.get(column)
                    }

                if status not in ["UNSET", "PASS"] and table_data['table_status'] != "ERROR":
                    table_data['table_status'] = status

            table_entries.append({
                'table_name': table_name,
                'table_data': table_data,
                'ordering': cells[0]['ordering']
            })

        table_entries.sort(key=lambda x: x['ordering'])

        return [{entry['table_name']: entry['table_data']} for entry in table_entries]

    async def get_test_graphs(self, test_id: UUID, start_date: datetime | None = None,
                              end_date: datetime | None = None, table_names: list[str] | None = None):
        runs_details, tables_meta = await asyncio.gather(self._get_runs_details(test_id),
                                                         self._get_tables_metadata(test_id=test_id))

        if table_names:
            tables_meta = [table for table in tables_meta if table.name in table_names]

        tables_results = await asyncio.gather(*(
            asyncio.gather(
                self._get_tables_data(test_id=test_id, table_name=table.name, ignored_runs=runs_details.ignored,
                                      start_date=start_date, end_date=end_date),
                self.get_best_results(test_id=test_id, name=table.name, runs_details=runs_details))
            for table in tables_meta))

        graphs = []
        releases_filters = set()
        for table, (data, best_results) in zip(tables_meta, tables_results):
            if not data:
                continue
            main_package = tables_meta[0].sut_package_name
            if not main_package:
                main_package = _identify_most_changed_package(
                    [pkg for sublist in runs_details.packages.values() for pkg in sublist])
            releases_map = _split_results_by_release(runs_details.packages, main_package=main_package)
            graphs.extend(
                create_chartjs(table, data, best_results, releases_map=releases_map, runs_details=runs_details, main_package=main_package))
            releases_filters.update(releases_map.keys())
        ticks = calculate_graph_ticks(graphs)
        return graphs, ticks, list(releases_filters)

    async def is_results_exist(self, test_id: UUID):
        """Verify if results for given test id exist at all."""
        return bool(await ArgusGenericResultMetadata.find(test_id=test_id).only("name").limit(1).all())

    async def get_best_results(self, test_id: UUID, name: str,
                               runs_details: RunsDetails | None = None) -> dict[str, List[BestResult]]:
        if runs_details is None:
            runs_details = await self._get_runs_details(test_id)
        rows = await select_rows(ArgusBestResultData.find(test_id=test_id, name=name),
                                 "key", "value", "result_date", "run_id")
        best_results = [BestResult(**best) for best in rows if best["run_id"] not in runs_details.ignored]
        best_results_map = defaultdict(list)
        for best in sorted(best_results, key=lambda x: x.result_date):
            best_results_map.setdefault(best.key, []).append(best)
        return best_results_map

    async def update_best_results(self, test_id: UUID, table_name: str, cells: list[Cell],
                                  table_metadata: ArgusGenericResultMetadata,
                                  run_id: UUID) -> dict[str, List[BestResult]]:
        """update best results for given test_id and table_name based on cells values - if any value is better than current best"""
        higher_is_better_map = {meta.name: meta.higher_is_better for meta in table_metadata.columns_meta}
        best_results = await self.get_best_results(test_id=test_id, name=table_name)
        for cell in cells:
            if cell.value is None:
                # textual value, skip
                continue
            key = f"{cell.column}:{cell.row}"
            if higher_is_better_map[cell.column] is None:
                # skipping updating best value when higher_is_better is not set (not enabled by user)
                continue
            current_best = best_results.get(key)[-1] if key in best_results else None
            is_better = partial(operator.gt, cell.value) if higher_is_better_map[cell.column] \
                else partial(operator.lt, cell.value)
            if current_best is None or is_better(current_best.value):
                result_date = datetime.now(timezone.utc)
                best_results[key].append(BestResult(key=key, value=cell.value, result_date=result_date, run_id=run_id))
                await ArgusBestResultData(test_id=test_id, name=table_name, key=key, value=cell.value,
                                          result_date=result_date, run_id=run_id).save()
        return best_results

    async def _exclude_disabled_tests(self, test_ids: list[UUID]) -> list[UUID]:
        enabled = set()
        for batch in chunk(test_ids):
            rows = await ArgusTest.find(id__in=batch).only("id", "enabled").values_list("id", "enabled").all()
            enabled.update(test_id for test_id, is_enabled in rows if is_enabled)
        return [test_id for test_id in test_ids if test_id in enabled]

    async def get_tests_by_version(self, sut_package_name: str, test_ids: list[UUID]) -> dict:
        """
        Get the latest run details for each test method, excluding ignored runs.
        Returns:
            {
                'versions': {version: {test_id: {test_method: {'run_id': run_id, 'status': status}}}},
                'test_info': {test_id: {'name': test_name, 'build_id': build_id}}
            }
        Currently works only with scylla-cluster-tests plugin (due to test_method field requirement)
        """
        plugin = TestRunService().get_plugin("scylla-cluster-tests")
        result = defaultdict(lambda: defaultdict(dict))
        test_info = {}
        test_ids = await self._exclude_disabled_tests(test_ids)
        rows_per_test = await gather_limited(
            select_rows(plugin.model.find(test_id=test_id), "id", "status", "investigation_status",
                        "build_id", "build_number", "test_method", "started_by")
            for test_id in test_ids)
        packages_by_run = await SCTPackage.for_runs(
            row["id"] for rows in rows_per_test for row in rows
            if row["investigation_status"].lower() != "ignored" and row["test_method"])
        for test_id, rows in zip(test_ids, rows_per_test):
            for row in rows:
                if row["investigation_status"].lower() == "ignored":
                    continue
                packages = packages_by_run.get(row["id"], [])
                test_method = row['test_method']
                if not test_method:
                    continue
                for sut_name in [f"{sut_package_name}-upgraded",
                                 f"{sut_package_name}-upgrade-target",
                                 sut_package_name,
                                 f"{sut_package_name}-target"
                                 ]:
                    sut_version = next(
                        (f"{pkg.version}-{pkg.date}-{pkg.revision_id}" for pkg in packages if pkg.name == sut_name), None)
                    if sut_version:
                        break
                if sut_version is None:
                    continue
                method_name = test_method.rsplit('.', 1)[-1]

                if method_name not in result[sut_version][str(test_id)]:
                    result[sut_version][str(test_id)][method_name] = {
                        'run_id': str(row['id']),
                        'build_id': row['build_id'],
                        'build_number': row['build_number'],
                        'status': row['status'],
                        'started_by': row['started_by']
                    }

                if str(test_id) not in test_info:
                    test_info[str(test_id)] = {
                        'name': row['build_id'].rsplit('/', 1)[-1],
                        'build_id': row['build_id']
                    }

        return {
            'versions': {version: dict(tests) for version, tests in result.items()},
            'test_info': test_info
        }

    async def create_argus_graph_view(self, test_id: UUID, name: str, description: str) -> ArgusGraphView:
        view_id = uuid4()
        graph_view = ArgusGraphView(test_id=test_id, id=view_id, name=name, description=description)
        await graph_view.save()
        return graph_view

    async def update_argus_graph_view(self, test_id: UUID, view_id: UUID, name: str, description: str,
                                      graphs: dict[str, str]) -> ArgusGraphView:
        try:
            graph_view = await ArgusGraphView.get(test_id=test_id, id=view_id)
        except DocumentNotFound:
            raise ValueError(f"GraphView with id {view_id} does not exist for test {test_id}")

        existing_keys = set(graph_view.graphs.keys())
        new_keys = set(graphs.keys())
        keys_to_remove = existing_keys - new_keys

        if keys_to_remove:
            await ArgusGraphView.find(test_id=test_id, id=view_id).update(graphs__remove=set(keys_to_remove))

        if graphs:
            await ArgusGraphView.find(test_id=test_id, id=view_id).update(graphs__update=graphs)

        await ArgusGraphView.find(test_id=test_id, id=view_id).update(
            name=name,
            description=description
        )

        return await ArgusGraphView.get(test_id=test_id, id=view_id)

    async def get_argus_graph_views(self, test_id: UUID) -> list[ArgusGraphView]:
        return await ArgusGraphView.find(test_id=test_id).all()

    async def _resolve_release_id(self, release: str) -> UUID:
        try:
            rows = await select_rows(ArgusRelease.find(id=UUID(release)), "id")
        except ValueError:
            rows = await select_rows(ArgusRelease.find(name=release), "id")
        if not rows:
            raise DataValidationError(f"Release not found: {release}")
        return rows[0]["id"]

    async def _get_release_tables(self, release: str, table_filter: str | None = None
                                  ) -> list[tuple[dict, list[ArgusGenericResultMetadata]]]:
        release_id = await self._resolve_release_id(release)
        tests = await select_rows(ArgusTest.find(release_id=release_id),
                                  "id", "name", "build_system_id", "plugin_name")
        tables_per_test = await gather_limited(self._get_tables_metadata(test_id=test["id"]) for test in tests)
        needle = table_filter.lower() if table_filter else None
        return [(test, [table for table in tables if not needle or needle in table.name.lower()])
                for test, tables in zip(tests, tables_per_test)]

    async def get_release_result_tables(self, release: str, include_hidden: bool = False) -> list[dict]:
        """Every generic result table name of a release, with the tests that submit it."""
        catalog: dict[str, dict] = {}
        for test, tables in await self._get_release_tables(release):
            for table in tables:
                entry = catalog.setdefault(table.name, {"name": table.name, "description": table.description,
                                                        "columns": [], "tests": 0})
                entry["tests"] += 1
                for column in table.columns_meta:
                    if (include_hidden or column.visible is not False) and column.name not in entry["columns"]:
                        entry["columns"].append(column.name)
        return sorted(catalog.values(), key=lambda entry: entry["name"])

    async def _get_window_runs(self, test: dict, since: datetime, until: datetime | None,
                               run_limit: int) -> tuple[dict[UUID, dict], bool]:
        """The newest ``run_limit`` runs of a test that started in the window.

        Ignored runs are left out and do not count against the limit. The read grows past each
        ignored run until it holds ``run_limit + 1`` runs that are not ignored, or the window ends.
        The flag is true when the limit left out older runs that are not ignored.
        """
        plugin = TestRunService().get_plugin(test["plugin_name"]) if test["plugin_name"] else None
        if not plugin or not test["build_system_id"]:
            return {}, False
        query = plugin.model.find(build_id=test["build_system_id"]).filter(start_time__gte=since)
        if until:
            query = query.filter(start_time__lte=until)
        read_limit = run_limit + 1
        while True:
            rows = await select_rows(query.limit(read_limit), "id", "start_time", "investigation_status",
                                     "build_number", "scylla_version")
            runs = [row for row in rows if (row["investigation_status"] or "").lower() != "ignored"]
            if len(runs) > run_limit or len(rows) < read_limit:
                break
            read_limit += run_limit + 1 - len(runs)
        return {row["id"]: row for row in runs[:run_limit]}, len(runs) > run_limit

    async def _get_runs_cells(self, test_id: UUID, table_name: str, run_ids: list[UUID],
                              columns: list[str] | None = None) -> list[dict]:
        """The cells of the runs in one table, restricted to ``columns`` when it is set.

        The database restricts the columns when the run and column keys of one query stay within
        ``CELL_KEYS_PER_QUERY``. A longer column list reads every column, and the caller filters.
        """
        columns = list(dict.fromkeys(columns or []))
        if len(columns) > CELL_KEYS_PER_QUERY:
            columns = []
        column_clause = f" AND column IN ({', '.join('?' * len(columns))})" if columns else ""
        cells = []
        for batch in chunk(run_ids, CELL_KEYS_PER_QUERY // max(len(columns), 1)):
            raw_query = ("SELECT run_id, column, row, value, value_text, status, sut_timestamp "
                         f"FROM {ArgusGenericResultData._get_keyspace()}.{ArgusGenericResultData.table_name()} "
                         f"WHERE test_id = ? AND name = ? AND run_id IN ({', '.join('?' * len(batch))})"
                         f"{column_clause}")
            cells.extend(await execute_raw(raw_query, [test_id, table_name, *batch, *columns]))
        return cells

    async def get_release_results(self, release: str, table_filter: str, statuses: list[str] | None = None,
                                  since: datetime | None = None, until: datetime | None = None,
                                  sut_since: datetime | None = None, sut_until: datetime | None = None,
                                  include_hidden: bool = False, columns: list[str] | None = None,
                                  run_limit: int = DEFAULT_RUN_LIMIT,
                                  table_limit: int = DEFAULT_TABLE_LIMIT) -> list[dict]:
        """Generic results of every test in a release, grouped by table, then test, then run.

        ``since``/``until`` filter on the start time of the run. ``since`` defaults to
        ``RELEASE_RESULTS_WINDOW`` before ``until``, or before now when ``until`` is not set.
        ``sut_since``/``sut_until`` filter on ``sut_timestamp``, the date of the SUT build.
        ``columns`` keeps only the cells of these columns.
        A filter that matches more than ``table_limit`` (test, table) pairs is an error.
        Each test reads at most ``run_limit`` runs, and ``runs_truncated`` says when it read fewer
        runs than the window holds. Columns marked as hidden are left out unless ``include_hidden`` is set.
        """
        if not table_filter or not table_filter.strip():
            raise DataValidationError("The table filter must not be empty")
        since = since or (until or datetime.now(timezone.utc)) - RELEASE_RESULTS_WINDOW
        release_tables = await self._get_release_tables(release, table_filter.strip())
        release_tables = [(test, tables) for test, tables in release_tables if tables]
        table_reads = sum(len(tables) for _, tables in release_tables)
        if table_reads > table_limit:
            raise DataValidationError(f"The table filter matches {table_reads} tables across the tests of the release, "
                                      f"more than {table_limit}. Use a longer table filter, or a higher table limit.")
        runs_per_test = await gather_limited(self._get_window_runs(test, since, until, run_limit)
                                             for test, _ in release_tables)
        pairs = [(test, table, runs, truncated)
                 for (test, tables), (runs, truncated) in zip(release_tables, runs_per_test) if runs
                 for table in tables]
        cells_per_pair = await gather_limited(self._get_runs_cells(test["id"], table.name, list(runs), columns)
                                              for test, table, runs, _ in pairs)

        grouped: dict[str, dict] = {}
        for (test, table, test_runs, truncated), cells in zip(pairs, cells_per_pair):
            hidden = set() if include_hidden else {col.name for col in table.columns_meta if col.visible is False}
            runs: dict[UUID, dict] = {}
            for cell in cells:
                if cell["column"] in hidden or (columns and cell["column"] not in columns) \
                        or (statuses and cell["status"] not in statuses):
                    continue
                sut_timestamp = cell["sut_timestamp"].replace(tzinfo=timezone.utc) if cell["sut_timestamp"] else None
                if (sut_since and (not sut_timestamp or sut_timestamp < sut_since)) or \
                        (sut_until and (not sut_timestamp or sut_timestamp > sut_until)):
                    continue
                run_info = test_runs[cell["run_id"]]
                run = runs.setdefault(cell["run_id"], {
                    "run_id": cell["run_id"],
                    "build_number": run_info["build_number"],
                    "scylla_version": run_info["scylla_version"],
                    "started_at": run_info["start_time"].replace(tzinfo=timezone.utc),
                    "sut_timestamp": sut_timestamp,
                    "cells": [],
                })
                run["cells"].append({
                    "row": cell["row"],
                    "column": cell["column"],
                    "value": cell["value"] if cell["value"] is not None else cell["value_text"],
                    "status": cell["status"],
                })
            if not runs:
                continue
            group = grouped.setdefault(table.name, {"table": table.name, "description": table.description, "tests": []})
            group["tests"].append({
                "test_id": test["id"],
                "test_name": test["name"],
                "build_id": test["build_system_id"],
                "runs_truncated": truncated,
                "runs": sorted(runs.values(), key=lambda run: run["started_at"], reverse=True),
            })
        return sorted(grouped.values(), key=lambda group: group["table"])
