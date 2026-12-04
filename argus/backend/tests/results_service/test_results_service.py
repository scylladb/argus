from datetime import datetime, timedelta, UTC
from time import sleep
from uuid import uuid4

import pytest
from argus.backend.models.result import ArgusGenericResultMetadata, ArgusGenericResultData, ColumnMetadata, ArgusGraphView
from argus.backend.plugins.sct.testrun import SCTTestRun
from argus.backend.plugins.sct.service import SCTService
from argus.backend.service.results_service import ResultsService


@pytest.fixture
async def setup_data(argus_db):
    test_id = uuid4()
    table = ArgusGenericResultMetadata(
        test_id=test_id,
        name='Test Table',
        columns_meta=[
            ColumnMetadata(name='col1', unit='ms', type='FLOAT', higher_is_better=False)
        ],
        rows_meta=['row1'],
        validation_rules={}
    )
    data = [
        await ArgusGenericResultData(
            test_id=test_id,
            name=table.name,
            run_id=uuid4(),
            column='col1',
            row='row1',
            sut_timestamp=datetime.today() - timedelta(days=10),
            value=100.0,
            status='UNSET'
        ).save(),
        await ArgusGenericResultData(
            test_id=test_id,
            name=table.name,
            run_id=uuid4(),
            column='col1',
            row='row1',
            sut_timestamp=datetime.today() - timedelta(days=5),
            value=150.0,
            status='UNSET'
        ).save(),
        await ArgusGenericResultData(
            test_id=test_id,
            name=table.name,
            run_id=uuid4(),
            column='col1',
            row='row1',
            sut_timestamp=datetime.today() - timedelta(days=1),
            value=200.0,
            status='UNSET'
        ).save()
    ]
    return test_id, table, data


async def test_results_service_should_return_results_within_date_range(setup_data):
    test_id, table, data = setup_data
    service = ResultsService()

    start_date = datetime.today() - timedelta(days=7)
    end_date = datetime.today() - timedelta(days=2)

    filtered_data = await service._get_tables_data(
        test_id=test_id,
        table_name=table.name,
        ignored_runs=[],
        start_date=start_date,
        end_date=end_date
    )

    assert len(filtered_data) == 1
    assert filtered_data[0].value == 150.0


async def test_results_service_should_return_no_results_outside_date_range(setup_data):
    test_id, table, data = setup_data
    service = ResultsService()

    start_date = datetime.today() - timedelta(days=20)
    end_date = datetime.today() - timedelta(days=15)

    filtered_data = await service._get_tables_data(
        test_id=test_id,
        table_name=table.name,
        ignored_runs=[],
        start_date=start_date,
        end_date=end_date
    )

    assert len(filtered_data) == 0


async def test_results_service_should_return_all_results_with_no_date_range(setup_data):
    test_id, table, data = setup_data
    service = ResultsService()

    filtered_data = await service._get_tables_data(
        test_id=test_id,
        table_name=table.name,
        ignored_runs=[]
    )

    assert len(filtered_data) == 3


async def test_get_tests_by_version_groups_runs_correctly(argus_db):
    test_id1 = uuid4()
    test_id2 = uuid4()
    run_id1 = uuid4()
    run_id2 = uuid4()
    run_id3 = uuid4()
    run_id4 = uuid4()
    pkg_v4_0 = dict(name='scylla', version='4.0', date='2021-01-01', revision_id='', build_id='')
    pkg_v4_1 = dict(name='scylla', version='4.1', date='2021-02-01', revision_id='', build_id='')

    start_time = datetime.now(UTC)
    await SCTTestRun(
        id=run_id1,
        build_id='release/group/build_id1',
        build_job_url='http://jenkins/job/build_id1/',
        test_id=test_id1,
        test_method='test_method1',  # Changed to 'test_method'
        investigation_status='',
        start_time = start_time + timedelta(milliseconds=1)
    ).save()
    await SCTTestRun(
        id=run_id2,
        build_id='release/group/build_id1',
        build_job_url='http://jenkins/job/build_id1/',
        test_id=test_id1,
        test_method='test_method2',  # Changed to 'test_method'
        investigation_status='ignored',
        start_time = start_time + timedelta(milliseconds=2)
    ).save()
    await SCTTestRun(
        id=run_id3,
        build_id='release/group/build_id1',
        build_job_url='http://jenkins/job/build_id1/',
        test_id=test_id2,
        test_method='test_method1',  # Changed to 'test_method'
        investigation_status='',
        start_time = start_time + timedelta(milliseconds=3)
    ).save()
    await SCTTestRun(
        id=run_id4,
        build_id='release/group/build_id1',
        build_job_url='http://jenkins/job/build_id1/',
        test_id=test_id2,
        test_method='test_method1',  # Changed to 'test_method'
        investigation_status='',
        start_time = start_time + timedelta(milliseconds=4)
    ).save()

    for run_id, package in ((run_id1, pkg_v4_0), (run_id2, pkg_v4_0), (run_id3, pkg_v4_0), (run_id4, pkg_v4_1)):
        await SCTService.submit_packages(run_id, [package])

    sut_package_name = 'scylla'
    test_ids = [test_id1, test_id2]
    service = ResultsService()
    async def keep_all(test_ids):
        return test_ids

    service._exclude_disabled_tests = keep_all
    result = await service.get_tests_by_version(sut_package_name, test_ids)

    expected_result = {'test_info': {str(test_id1): {'build_id': 'release/group/build_id1',
                                                     'name': 'build_id1'},
                                     str(test_id2): {'build_id': 'release/group/build_id1',
                                                     'name': 'build_id1'}},
                       'versions': {'4.0-2021-01-01-': {
                           str(test_id1): {'test_method1': {'run_id': str(run_id1),
                                                            'build_id': 'release/group/build_id1',
                                                            'build_number': None,
                                                            'started_by': None,
                                                            'status': 'created'}},
                           str(test_id2): {'test_method1': {'run_id': str(run_id3),
                                                            'build_id': 'release/group/build_id1',
                                                            'build_number': None,
                                                            'started_by': None,
                                                            'status': 'created'}}},
                           '4.1-2021-02-01-': {str(test_id2): {
                               'test_method1': {'run_id': str(run_id4),
                                                'build_id': 'release/group/build_id1',
                                                'build_number': None,
                                                'started_by': None,
                                                'status': 'created'}}}}}
    assert result == expected_result


async def test_create_update_argus_graph_view_should_create() -> None:
    service = ResultsService()
    test_id = uuid4()
    await service.create_argus_graph_view(test_id, "MyView", "MyDescription")
    result = (await service.get_argus_graph_views(test_id))[0]
    assert result is not None
    assert result.name == "MyView"
    assert result.description == "MyDescription"
    assert result.graphs == {}


async def test_create_update_argus_graph_view_should_update() -> None:
    service = ResultsService()
    test_id = uuid4()
    graph_view = await service.create_argus_graph_view(test_id, "OldName", "OldDesc")
    await service.update_argus_graph_view(test_id, graph_view.id, "NewName", "NewDesc", {"graph2": "new_data"})
    updated = (await service.get_argus_graph_views(test_id))[0]
    assert updated.name == "NewName"
    assert updated.description == "NewDesc"
    assert updated.graphs == {"graph2": "new_data"}


async def test_get_argus_graph_views_should_return_list() -> None:
    service = ResultsService()
    test_id = uuid4()
    await service.create_argus_graph_view(test_id, "View1", "Desc1")
    await service.create_argus_graph_view(test_id, "View2", "Desc2")
    views = await service.get_argus_graph_views(test_id)
    assert len(views) == 2
