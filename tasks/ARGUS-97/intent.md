# ARGUS-97 — Clean resources for xcloud runs

## Problem

The Resources tab of an SCT run offers two ways to clean the run's
resources: the "Clean with jenkins" link to the `hydra-clean-test-resources`
job, and the copyable "Hydra Clean Resources" command. Both pass only the
test id and the backend.

SCT-80 added two parameters to `hydra-clean-test-resources`, `xcloud_provider`
and `xcloud_env`. SCT needs them, as `SCT_XCLOUD_PROVIDER` and
`SCT_XCLOUD_ENV`, to clean a run on the `xcloud` backend. Argus fills
neither, so the cleanup of an xcloud run fails from both entry points.

## Who it affects

Engineers who clean the leftover resources of an SCT run on the `xcloud`
backend (Scylla Cloud) from Argus.

## Evidence

ARGUS-97:

> In https://scylladb.atlassian.net/browse/SCT-80 new param was added to
> clean resources job - and Argus is not supporting it.

SCT-80, comment on 2026-02-09:

> manual trigger from Argus doesn’t work (both for jenkins and command
> generated for hydra):
> https://jenkins.scylladb.com/view/QA/job/QA-tools/job/hydra-clean-test-resources/483/pipeline-overview/
> `AssertionError: xcloud_provider must be set for xcloud backend`

SCT-80, comment on 2026-02-10:

> in the second commit, the needed xcloud backend-related params were added
> for the `hydra-clean-test-resources` pipeline in SCT. But the params in
> that pipeline are filled by Argus.

The pipeline parameters, from
`jenkins-pipelines/qa/hydra-clean-test-resources.jenkinsfile` in
scylladb/scylla-cluster-tests (PR 13550):

```groovy
        string(defaultValue: '',
               description: 'Cloud provider for xcloud backend (aws, gce). Required when backend=xcloud.',
               name: 'xcloud_provider')
        string(defaultValue: '',
               description: 'Scylla Cloud environment (lab, staging, prod). Required when backend=xcloud.',
               name: 'xcloud_env')
```

```bash
                            if [[ "${params.backend}" == "xcloud" ]] ; then
                                export SCT_XCLOUD_PROVIDER="${params.xcloud_provider}"
                                export SCT_XCLOUD_ENV="${params.xcloud_env}"
                            fi
```

## What good looks like

For an xcloud run, the "Clean with jenkins" link opens the job with
`xcloud_provider` and `xcloud_env` filled from the run's configuration, and
the copied hydra command sets `SCT_XCLOUD_PROVIDER` and `SCT_XCLOUD_ENV`. The
cleanup no longer fails with `xcloud_provider must be set for xcloud backend`.
Runs on other backends get the same link and command as today.

## Out of scope

- Changes to the SCT pipeline or to the SCT client.
- Cleanup of xcloud runs that never submitted their `sct_config`, since
  Argus has no provider or environment for them.
